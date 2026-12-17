// State and logic for one native player window: playback, tracks, subtitles, markers and previews from the
// server's /api/*. Drives MPVController; the views just read these published values.

import SwiftUI
import AppKit
import QuartzCore
import ImageIO
import Combine

struct MediaTrack: Identifiable, Hashable {
    let id: Int            // mpv track id
    let kind: String       // "audio" | "sub" | "video"
    let label: String
    let detail: String
    let selected: Bool
    var codec: String = ""
    var title: String? = nil
    var lang: String? = nil
    var forced: Bool = false
    var external: Bool = false
    var sdh: Bool = false
    var isCommentary: Bool { (title ?? "").lowercased().contains("commentary") }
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
    @Published var paused = false { didSet { updateSleepGuard() } }
    @Published var buffering = true
    @Published var cachedUntil: Double = 0
    @Published var cacheSeconds: Double = 0       // how much is buffered ahead of the playhead
    @Published var cachePercent: Int?             // mpv's cache-buffering-state while it's refilling (0–100)
    @Published var sourceKind: MPVController.SourceKind = .http
    @Published var volume: Double = UserDefaults.standard.object(forKey: "playerVolume") as? Double ?? 100
    @Published var muted = false
    @Published var subDelay: Double = 0
    @Published var errorText: String?
    /// "Try again" is offered (load watchdog fired or mpv reported an error).
    @Published var canRetry = false
    /// True from opening an item until its first frame is on screen (loading overlay with the title art).
    @Published var loading = true
    @Published var loadStage = "Loading…"
    @Published var hdrLabel: String?

    // tracks
    @Published var audioTracks: [MediaTrack] = []
    @Published var subtitleTracks: [MediaTrack] = []

    /// Menu order: your subtitle language first (full → SDH → forced), Nimbus downloads, then the rest A–Z.
    /// Your subtitle language first, then the original language (the first audio preference / the audio playing).
    var subtitleGroups: TrackGroups {
        let playing = audioTracks.first(where: \.selected)?.lang ?? ""
        return TrackOrdering.subtitles(subtitleTracks, preferred: [audioPrefs.subLang] + audioPrefs.langs.prefix(1) + [playing])
    }
    /// Menu order: your preferred / original audio languages first, then the rest A–Z.
    var audioGroups: TrackGroups { TrackOrdering.audio(audioTracks, preferred: audioPrefs.langs) }

    /// Accent for checkmarks/selection in the player menus: the Nimbus theme colour if the page sent one.
    var accent: Color {
        // The live scheme (ThemeStore, updated over the bridge) wins; the colour sent with the play request is the
        // fallback for a page that predates the theme bridge.
        if UserDefaults.standard.data(forKey: "nimbus.theme.palette.v1") != nil { return Theme.accent }
        if let hex = request.themeAccentHex?.trimmingCharacters(in: CharacterSet(charactersIn: "# ")),
           hex.count == 6, let v = UInt32(hex, radix: 16) { return Color(hex: v) }
        return Theme.accent
    }

    // picture
    @Published var viewMode: ViewMode = .fit
    /// Convert-while-streaming quality (Quality tab). `.original` plays the file itself.
    @Published var streamQuality: StreamQuality = .original
    private var streamSession: String?
    private var streamSubs: [SubtitleFile] = []
    /// Auto: the step playing right now. Auto moves between the steps of `StreamQuality.autoLadder`.
    @Published var autoStep: StreamQuality = .p720
    /// While converting: the file's sound tracks and picture subtitles (the stream itself carries one sound track).
    @Published var streamAudioTracks: [StreamTrack] = []
    @Published var streamPictureSubs: [StreamTrack] = []
    @Published var isConverting = false
    /// A quality / sound-track change is being prepared while the current picture keeps playing.
    @Published var switching = false
    private var awaitingSwapFrame = false
    private var switchTask: Task<Void, Never>?
    private var streamAudio: Int?
    private var streamBurn: Int?
    private var autoLastSwitch = Date.distantPast
    private var autoQuietUntil = Date.distantPast      // seeks and fresh loads buffer for ordinary reasons
    private var autoGoodSince: Date?
    private var autoStallStart: Date?
    private var autoStalls: [Date] = []
    private var autoTop: StreamQuality?                // the server never upscales: highest step this file has
    private var autoCeiling: StreamQuality?            // a step that just failed; not retried for a while
    private var autoCeilingUntil = Date.distantPast
    private var autoFillKbps: Double = 0               // fastest the buffer filled since the last load
    private let streamClient = "mac-" + UUID().uuidString
    /// Auto sessions: the server's master-playlist variants, and mpv's video/sound track for each (by hls-bitrate).
    /// A quality change between them is a `vid`/`aid` switch: the picture keeps playing, no loading screen.
    private(set) var ladder: [StreamRendition] = []
    private var ladderVideo: [(id: Int, bw: Int)] = []
    private var ladderAudio: [(id: Int, bw: Int)] = []
    private var ladderWant: StreamQuality?             // the step to select once mpv has listed the variants
    /// Auto at home on another server: playing the file itself; `autoFellBackFor` = the item that stalled and moved
    /// to the converted ladder (not tried direct again for it).
    private var autoDirect = false
    private var autoFellBackFor: String?
    /// "4K", "1080p"… of the file itself (for the Quality badge).
    @Published var sourceResLabel: String?
    /// The compact Quality menu (control-bar badge or the top-right badge).
    @Published var showQualityMenu = false {
        didSet { if showQualityMenu { if showTrackMenu { showTrackMenu = false }; if showEpisodes { showEpisodes = false } } }
    }
    @Published var qualityMenuFromTop = false
    @Published var osdText: String?
    private var osdTimer: Timer?
    /// Black bars burned into the image (e.g. a 2.39:1 film in a 16:9 file), detected once per file.
    private var encodedCrop: BarDetector.Crop?
    private var currentFile: URL?
    /// Burned-in bar detection for the current item: cache lookup at once, ffmpeg only after ~10 s of smooth
    /// playback (so it never competes with mpv while the file is opening). Cancelled on close / next item.
    private var barsTask: Task<Void, Never>?
    private var barsStatus = "–"

    // UI
    @Published var controlsVisible = true { didSet { if controlsVisible != oldValue { updateSubtitlePosition() } } }
    @Published var subtitleMode: SubtitleMode = .current
    /// Subtitles tab "Position" slider: % of the picture height above (+) or below (−) the default (−10…20), global.
    @Published var subtitleRaise: Double = min(max(UserDefaults.standard.double(forKey: PlayerModel.subtitleRaiseKey),
                                                   SubtitlePlacement.minUserRaisePercent),
                                               SubtitlePlacement.maxUserRaisePercent)
    static let subtitleRaiseKey = "playerSubtitleRaise"
    @Published var showDebugHUD = false
    @Published var debugLines: [String] = []
    @Published var showTrackMenu = false {
        didSet {
            if !showTrackMenu && subFinder != .closed { subFinder = .closed }
            if showTrackMenu && showEpisodes { showEpisodes = false }
            if showTrackMenu && showQualityMenu { showQualityMenu = false }
        }
    }
    /// Subtitles tab → "Download subtitles…" (OpenSubtitles / SubDL through the Nimbus server).
    @Published var subFinder: SubFinderState = .closed
    @Published var isFullScreen = false
    @Published var markers = Markers()
    @Published var showNextCard = false          // the "Next Episode" card is up (it never plays on by itself)
    /// The Episodes side panel (shows only): open state, the season it lists, and the keyboard highlight
    /// (an index into `request.items`).
    @Published var showEpisodes = false { didSet { if showEpisodes { showTrackMenu = false; showQualityMenu = false } else { episodeSelection = nil } } }
    @Published var episodeSeason: Int?
    @Published var episodeSelection: Int?
    /// Positions reached during this session, by item id — the panel's progress bars and resume points.
    @Published private(set) var sessionProgress: [String: EpisodeProgress] = [:]
    @Published var creditsDismissed = false

    private(set) var request: PlayRequest
    weak var bridge: WebBridge?
    weak var window: NSWindow?
    weak var videoView: MPVMetalView?
    var onClose: (() -> Void)?

    private var mpv: MPVController?
    /// Live AI upscaling (Upscaler.swift): GPU shaders in mpv, this device's Settings, switchable in the Quality menu.
    let upscaler: Upscaler
    private var upscalerWatch: AnyCancellable?
    private var hideTimer: Timer?
    private var progressTimer: Timer?
    private var markerTask: Task<Void, Never>?
    private var mediaInfoAudio: [Int: String] = [:]      // ffprobe stream index → "Dolby TrueHD 7.1 + Atmos"
    private var externalSubOffsets: [String: Double] = [:]
    private var closed = false
    private var pausedForCache = false
    /// mpv reached the end of the file (keep-open: it sits paused-ish on the last frame).
    private var atEnd = false
    /// The item `finishedItem` already handled: both `eof-reached` and END_FILE(eof) can report the same ending,
    /// and handling it twice skipped an episode (or closed the player after auto-playing the next one).
    private var finishedItemId: String?
    private var isSeeking = false
    private var loadTask: Task<Void, Never>?
    private var markersRefetchedLate = false
    private var markersFetchLog = "–"
    private var lastScrubSeek = Date.distantPast
    /// Load-stage timings for the ⌥⌘D HUD, seconds since `loadCurrent`.
    private var loadStarted = Date()
    private var loadTimings: [(String, Double)] = []
    private var watchdog: Task<Void, Never>?
    private var watchdogFired = false
    private static let loadTimeout: UInt64 = 20

    var item: PlayItem { request.items[request.current] }
    var hasNext: Bool { request.current + 1 < request.items.count }
    var nextItem: PlayItem? { hasNext ? request.items[request.current + 1] : nil }
    var baseURL: URL? { AppModel.shared.baseURL }

    /// AirPlay to an Apple TV (AirPlay.swift): the controls drive the TV while it plays there
    lazy var airplay: AirPlayController = { let a = AirPlayController(); a.model = self; return a }()
    private var airplayTick: Timer?

    init(request: PlayRequest, bridge: WebBridge?) {
        self.request = request
        self.bridge = bridge
        self.audioPrefs = request.audioPrefs
        self.upscaler = Upscaler(settings: request.upscale, animated: request.animated)
        // Connected to another server: start at that server's default for where this Mac is (home Wi-Fi / away).
        if let q = ClientMode.shared.defaultQuality { self.streamQuality = q }
        // Settings → Playback → "Quality on this device" wins. On this Mac's own library the file plays from disk, so
        // Auto / Highest available = the file itself; a fixed size still converts.
        if let setting = request.deviceQuality, let q = Self.quality(fromSetting: setting) {
            let ownLibrary = !ClientMode.shared.isClient
            self.streamQuality = ownLibrary && (q == .auto || q == .original) ? .original : q
        }
    }

    /// Language preferences for this show (updated when you pick a track, so the next episodes follow it).
    private var audioPrefs: AudioPrefs
    /// The automatic language pick runs once per episode/film, as soon as its track list is known.
    private var languageAppliedFor: String?

    // MARK: setup

    func attach(layer: CAMetalLayer) {
        guard mpv == nil else { return }
        do {
            let player = try MPVController(layer: layer, spatialAudio: AppModel.shared.spatialAudio,
                                           subtitleOptions: subtitleStyle.mpvProperties(mode: subtitleMode))
            player.onProperty = { [weak self] name, value in self?.propertyChanged(name, value) }
            player.onEvent = { [weak self] event in self?.handle(event) }
            mpv = player
            upscaler.onNotice = { [weak self] text in self?.showOSD(text) }
            // The badges and the Quality menu redraw when upscaling turns on/off.
            upscalerWatch = upscaler.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
            upscaler.attach(player)
            player.set("volume", double: volume)
            subMargin = targetSubMargin()
            player.set("sub-margin-y", String(subMargin))
            loadCurrent(start: request.start)
            progressTimer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
                Task { @MainActor in self?.reportProgress("tick"); self?.pingBarsScanner(); self?.autoTick() }
            }
        } catch {
            errorText = error.localizedDescription
        }
        poke()
    }

    /// quiet: a quality / sound-track change of the film that's playing. The picture keeps going until the new
    /// stream is ready (`prepared`), no loading screen is shown, and the position, markers and countdown are kept.
    private func loadCurrent(start: Double, prepared: StreamStart? = nil, quiet: Bool = false) {
        if !quiet { airplay.reset() }     // another video: AirPlay starts again from the button
        if !quiet {
            switchTask?.cancel(); switchTask = nil
            switching = false; awaitingSwapFrame = false
            position = 0
            duration = 0
            buffering = true
            loading = true
            loadStage = "Finding the file…"
            startWatchdog()
            markers = Markers()
            showNextCard = false
            creditsDismissed = false
        }
        errorText = nil
        canRetry = false
        loadStarted = Date()
        loadTimings = []
        audioTracks = []
        languageAppliedFor = nil
        tracksLoaded = false
        subtitleTracks = []
        mediaInfoAudio = [:]
        hdrLabel = nil
        sourceResLabel = nil
        upscaler.newFile()
        externalSubOffsets = [:]
        styledTrack = nil
        assHeader = nil
        if lastSubPos != 100 { lastSubPos = 100; mpv?.set("sub-pos", "100") }
        if !lastStyleOverrides.isEmpty { lastStyleOverrides = ""; mpv?.set("sub-ass-style-overrides", "") }
        encodedCrop = nil
        pixelAspect = 1; videoRotation = 0; videoSize = (0, 0)
        currentFile = nil
        barsTask?.cancel(); barsTask = nil
        BarDetector.cancelAll()
        barsStatus = "–"
        mpv?.set("video-crop", "")
        pausedForCache = false
        atEnd = false
        finishedItemId = nil
        updateSleepGuard()
        isSeeking = false
        cachePercent = nil
        cacheSeconds = 0
        markersRefetchedLate = false
        // Open the file straight from disk / the Drive mount when this Mac has it; else stream over HTTP.
        loadTask?.cancel()
        let current = item
        let quality = streamQuality == .auto ? autoStep : streamQuality
        let wantAudio = streamAudio, wantBurn = streamBurn
        // The steps Auto uses (480p / 720p / 1080p) come as one adaptive session, so later changes don't reload.
        let adaptive = StreamQuality.autoLadder.contains(quality) && wantBurn == nil
        // Auto on another server's home network: the server plays the file untouched when the line can carry it.
        let askDirect = streamQuality == .auto && ClientMode.shared.isClient && ClientMode.shared.onHomeNetwork
            && autoFellBackFor != current.id && wantBurn == nil
        ladder = []; ladderVideo = []; ladderAudio = []; ladderWant = nil
        autoDirect = false
        streamSubs = []
        isConverting = false
        autoLastSwitch = Date()
        autoQuietUntil = Date().addingTimeInterval(15)
        autoGoodSince = nil; autoStallStart = nil; autoFillKbps = 0
        loadTask = Task { [weak self] in
            if prepared != nil || quality != .original || askDirect, let base = self?.baseURL {
                // Ask the server to shrink the film as it plays (HLS). Falls back to the file itself if it can't.
                let client = self?.streamClient ?? "mac"
                var stream = prepared, refusal: String? = nil
                if stream == nil {
                    (stream, refusal) = await StreamAPI.start(baseURL: base, video: current.path, quality: quality,
                                                              start: start, client: client, audio: wantAudio, burn: wantBurn,
                                                              adaptive: adaptive || askDirect, direct: askDirect ? true : nil)
                }
                guard let self, !Task.isCancelled, self.item.id == current.id, !self.closed else { return }
                if let stream, stream.directAuto {
                    self.autoDirect = true          // play the file below; autoTick moves to the ladder if it stalls
                    self.mark("auto: original at home")
                } else if let stream {
                    self.streamSession = stream.session
                    self.streamSubs = stream.subtitles
                    self.streamAudioTracks = stream.audioTracks
                    self.streamPictureSubs = stream.pictureSubtitles
                    self.isConverting = true
                    if self.streamQuality == .auto, let actual = StreamQuality(rawValue: stream.quality), actual != quality,
                       StreamQuality.autoLadder.contains(actual) {
                        self.autoStep = actual          // the file is smaller than the step asked for
                        self.autoTop = actual
                    }
                    if stream.adaptive, !stream.renditions.isEmpty {
                        self.ladder = stream.renditions
                        self.ladderWant = quality
                        let have = StreamQuality.autoLadder.filter { q in stream.renditions.contains { $0.id == q.rawValue } }
                        if let top = have.last { self.autoTop = top }
                        // mpv opens the variant with the highest BANDWIDTH at or below this: start on the asked step
                        if let r = stream.renditions.first(where: { $0.id == quality.rawValue }) {
                            self.mpv?.set("hls-bitrate", String(r.bandwidth ?? Int(r.kbps * 1250)))
                        }
                    } else {
                        self.mpv?.set("hls-bitrate", "max")
                    }
                    self.mark("stream \(quality.rawValue)")
                    self.sourceKind = .http
                    self.currentFile = nil
                    self.loadStage = "Converting to \(quality.label)…"
                    self.sendLoad(stream.url, start: start, source: .http, quiet: quiet)
                    return
                } else if !askDirect {
                    self.streamQuality = .original
                    self.showOSD(refusal ?? "Couldn't convert right now — playing the original")
                }
            }
            let src = await LocalMedia.shared.resolve(current, baseURL: self?.baseURL)
            guard let self, !Task.isCancelled, self.item.id == current.id, !self.closed else { return }
            self.mark("resolved (\(src.kind.rawValue))")
            self.sourceKind = src.kind
            self.currentFile = src.url
            self.loadStage = src.kind == .driveFile ? "Opening from Google Drive…" : "Opening…"
            self.sendLoad(src.url, start: quiet ? self.position : start, source: src.kind, quiet: quiet)
        }
        if !quiet {
            fetchMarkers()
            fetchMediaInfo()
            fetchPreviews()
        }
    }

    /// Hands the file to mpv. A quiet swap starts from wherever the old stream has got to by now (it kept playing
    /// while the new one got ready) and, if no picture comes within 8 s, falls back to the normal loading screen.
    private func sendLoad(_ url: URL, start: Double, source: MPVController.SourceKind, quiet: Bool) {
        if quiet {
            awaitingSwapFrame = true
            let itemId = item.id
            switchTask = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 8_000_000_000)
                guard let self, !Task.isCancelled, !self.closed, self.item.id == itemId, self.awaitingSwapFrame else { return }
                self.awaitingSwapFrame = false
                self.switching = false
                self.loading = true
                self.loadStage = "Starting…"
                self.startWatchdog()
            }
        }
        mpv?.load(url, start: quiet ? max(start, position) : start, source: source)
        mark("loadfile sent")
    }

    // MARK: mpv callbacks

    private func propertyChanged(_ name: String, _ value: Any?) {
        switch name {
        case "time-pos":
            if let v = value as? Double {
                position = v
                partyPush()
                checkMarkers()
                // Late refetch: credits markers are often only worked out while the episode plays.
                if !markersRefetchedLate, duration > 0, v / duration >= 0.8 {
                    markersRefetchedLate = true
                    fetchMarkers()
                }
            }
        case "duration":
            if let v = value as? Double { duration = v }
        case "pause":
            let p = (value as? Bool) ?? false
            if p != paused {
                paused = p
                if p { reportProgress("pause"); showControls() }
                partyPush(force: true)
            }
        case "paused-for-cache":
            pausedForCache = (value as? Bool) ?? false
            partyPush(force: true)
            buffering = pausedForCache || isSeeking
            if !pausedForCache { cachePercent = nil }
        case "seeking":
            isSeeking = (value as? Bool) ?? false
            buffering = pausedForCache || isSeeking
            if isSeeking { autoQuietUntil = Date().addingTimeInterval(12); autoStallStart = nil }
        case "cache-speed":
            if let v = value as? Int64, v > 0 { autoFillKbps = max(autoFillKbps, Double(v) * 8 / 1000) }
        case "cache-buffering-state":
            if let v = value as? Int64, pausedForCache { cachePercent = Int(min(max(v, 0), 100)) }
        case "demuxer-cache-duration":
            if let v = value as? Double { cacheSeconds = v; autoTick() }
        case "demuxer-cache-time":
            if let v = value as? Double { cachedUntil = v }
        case "volume":
            if let v = value as? Double { volume = v }
        case "mute":
            muted = (value as? Bool) ?? false
        case "eof-reached":
            // keep-open=yes: mpv pauses on the last frame instead of ending the file
            if (value as? Bool) == true { atEnd = true; updateSleepGuard(); finishedItem() }
            else if (value as? Bool) == false, atEnd { atEnd = false; finishedItemId = nil; updateSleepGuard() }
        case "sub-delay":
            if let v = value as? Double { subDelay = v }
        case "video-params/primaries":
            updateHDRLabel()
            readVideoGeometry()
            refreshVideoAspect()
            applyViewMode(Self.savedViewMode(for: request.titleId), announce: false, remember: false)
        default:
            break
        }
    }

    private func handle(_ event: MPVController.Event) {
        switch event {
        case .fileLoaded:
            mark("file loaded")
            loadStage = "Starting…"
            buffering = false
            mpv?.set("start", "none")
            addExternalSubtitles()
            refreshTracks()
            updateHDRLabel()
            refreshVideoAspect()
            readVideoGeometry()
            scheduleBarDetection()
        case .tracksChanged:
            refreshTracks()
        case .endFile(let eof, let error):
            if let error {
                mark("error: \(error)")
                watchdog?.cancel()
                loading = false
                canRetry = true
                errorText = "This file couldn't be played (\(error)). Check that Google Drive is still connected."
                return
            }
            if eof { atEnd = true; updateSleepGuard(); finishedItem() }
        case .playbackRestart:
            if awaitingSwapFrame {              // the new quality's first frame: the switch is done
                awaitingSwapFrame = false
                switching = false
                switchTask?.cancel(); switchTask = nil
                mark("first frame (switch)")
                break
            }
            // First restart after a load = the first frame is up. Later ones are just seeks.
            guard loading else { break }
            mark("first frame")
            loading = false
            watchdog?.cancel()
            if watchdogFired { errorText = nil; canRetry = false }      // it got there after all
        case .shutdown:
            break
        }
    }

    // MARK: loading, watchdog, retry

    private func mark(_ stage: String) {
        loadTimings.append((stage, Date().timeIntervalSince(loadStarted)))
    }

    /// If no frame shows within 20 s, say so (instead of an endless black screen) and offer "Try again".
    /// Loading carries on underneath: if the first frame arrives later, the message disappears by itself.
    private func startWatchdog() {
        watchdog?.cancel()
        watchdogFired = false
        let itemId = item.id
        watchdog = Task { [weak self] in
            try? await Task.sleep(nanoseconds: Self.loadTimeout * 1_000_000_000)
            guard let self, !Task.isCancelled, !self.closed, self.item.id == itemId, self.loading else { return }
            self.watchdogFired = true
            self.mark("watchdog (\(Self.loadTimeout) s)")
            self.canRetry = true
            self.errorText = self.sourceKind == .driveFile
                ? "This is taking longer than usual. Google Drive may be slow to respond right now."
                : "This is taking longer than usual to start."
        }
    }

    /// "Try again": stop whatever mpv is stuck on and open the same item again from where you were.
    func retry() {
        guard !closed, let mpv else { return }
        BarDetector.cancelAll()
        mpv.command(["stop"])
        loadCurrent(start: position > 1 ? position : request.start)
    }

    // MARK: watch party (party.js drives this player through the bridge, so a party looks like normal playback)

    private var partyRate = 1.0
    private var lastPartyPush = Date.distantPast

    func partyCommand(_ cmd: String, value: Any?) {
        guard !closed else { return }
        let num = (value as? NSNumber)?.doubleValue
        switch cmd {
        case "play": mpv?.set("pause", flag: false)
        case "pause": mpv?.set("pause", flag: true)
        case "seek":
            if let n = num { mpv?.command(["seek", String(format: "%.3f", max(0, n)), "absolute+exact"]) }
        case "rate":
            if let n = num, (0.2...3.5).contains(n) { partyRate = n; mpv?.set("speed", double: n) }
        case "close": close()
        default: break
        }
        poke()
    }

    /// At most 4 a second while playing, at once on pause / buffering changes. Only while a party is on.
    func partyPush(force: Bool = false) {
        guard let bridge, bridge.partyWatch, !closed else { return }
        let now = Date()
        guard force || now.timeIntervalSince(lastPartyPush) >= 0.25 else { return }
        lastPartyPush = now
        bridge.sendPartyState(["pos": position, "dur": duration, "paused": paused, "rate": partyRate,
                               // what mpv really has buffered: a made-up figure told the party we were ready before
                               // there was any picture, so the others started without us
                               "buffering": pausedForCache, "ahead": (pausedForCache || duration <= 0) ? 0 : cacheSeconds])
    }

    // MARK: controls

    func togglePause() {
        if airplay.active { airplay.toggle(); poke(); return }
        mpv?.set("pause", flag: !paused)
        poke()
    }

    func seek(by seconds: Double) {
        if airplay.active { airplay.seek(to: airplay.position + seconds); poke(); return }
        mpv?.command(["seek", String(format: "%.2f", seconds), "relative"])
        poke()
    }

    func seek(to seconds: Double) {
        if airplay.active { airplay.seek(to: seconds); poke(); return }
        mpv?.command(["seek", String(format: "%.2f", max(0, seconds)), "absolute"])
        poke()
    }

    /// AirPlay took over: the picture here waits, the bar follows the TV.
    func pauseForCast() {
        mpv?.set("pause", flag: true)
        showOSD("Playing on your Apple TV · this screen is the remote")
        airplayTick?.invalidate()
        airplayTick = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, self.airplay.active else { return }
                self.position = self.airplay.position
                self.paused = !self.airplay.playing
            }
        }
    }

    /// AirPlay ended: carry on here from where the TV was.
    func resumeAfterCast(at t: Double) {
        airplayTick?.invalidate(); airplayTick = nil
        mpv?.command(["seek", String(format: "%.2f", max(0, t)), "absolute"])
        mpv?.set("pause", flag: false)
    }

    func showNotice(_ text: String) { showOSD(text) }

    /// While dragging the scrubber: cheap keyframe seeks (at most ~8 a second) so the picture follows the
    /// finger without making mpv decode exact frames it'll throw away. The exact seek happens on release.
    func scrub(to seconds: Double) {
        if airplay.active { return }      // the TV jumps on release
        let now = Date()
        guard now.timeIntervalSince(lastScrubSeek) > 0.12 else { return }
        lastScrubSeek = now
        mpv?.seekKeyframe(to: seconds)
        poke()
    }

    func setVolume(_ v: Double) {
        let clamped = min(max(v, 0), 100)
        mpv?.set("volume", double: clamped)
        if muted && clamped > 0 { mpv?.set("mute", flag: false) }
        UserDefaults.standard.set(clamped, forKey: "playerVolume")
    }

    func toggleMute() { mpv?.set("mute", flag: !muted); poke() }

    /// Picking a track by hand: switch (non-blocking), remember the language for the rest of this show (here and
    /// in the page's profile prefs), and pair subtitles with it.
    func selectAudio(_ id: Int) {
        mpv?.selectTrack("aid", id: id)
        guard let track = audioTracks.first(where: { $0.id == id }) else { return }
        let lang = LangCode.norm(track.lang ?? "")
        guard !lang.isEmpty else { return }
        audioPrefs.langs.removeAll { $0 == lang }
        audioPrefs.langs.insert(lang, at: 0)
        bridge?.sendAudioChoice(showKey: audioPrefs.showKey, titleId: request.titleId, lang: lang)
        pairSubtitles(withAudio: lang, userSwitched: true)
    }

    /// Automatic pick for a newly loaded file: your preferred language if the file has it (keeps every track
    /// available in the menu), then subtitles in your language if the audio isn't.
    private func applyLanguagePrefs() {
        guard languageAppliedFor != item.id, !audioTracks.isEmpty else { return }
        languageAppliedFor = item.id
        let current = audioTracks.first(where: \.selected)
        var chosen = current
        if let best = LangCode.pickAudio(audioTracks, langs: audioPrefs.langs), best.id != current?.id {
            mpv?.selectTrack("aid", id: best.id)
            chosen = best
        }
        let lang = LangCode.norm(chosen?.lang ?? "")
        let itemId = item.id
        // after addExternalSubtitles' own pick (600 ms) so this one wins
        Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 900_000_000)
            guard let self, self.item.id == itemId, !lang.isEmpty else { return }
            self.pairSubtitles(withAudio: lang, userSwitched: false)
        }
    }

    /// Foreign-language audio → full subtitles in your language; audio in your language → forced subtitles only
    /// (signs/foreign bits), and only switch off subtitles you didn't ask for.
    private func pairSubtitles(withAudio lang: String, userSwitched: Bool) {
        guard audioPrefs.autoSubs else { return }
        let mine = subtitleTracks.filter { TrackNaming.baseCode($0.lang) == audioPrefs.subLang }
        let selected = subtitleTracks.first(where: \.selected)
        if lang != audioPrefs.subLang {
            if let s = selected, !s.forced, !userSwitched { return }       // you already have subtitles on
            if let full = mine.first(where: { !$0.forced && !$0.isCommentary }), full.id != selected?.id {
                selectSubtitle(full.id, remember: false)
            }
        } else {
            if let forced = mine.first(where: \.forced) {
                if forced.id != selected?.id, selected == nil || userSwitched { selectSubtitle(forced.id, remember: false) }
            } else if userSwitched, let s = selected, mine.contains(where: { $0.id == s.id }),
                      !UserDefaults.standard.bool(forKey: "subtitlesOn") {
                selectSubtitle(nil, remember: false)
            }
        }
    }

    /// Switching subtitles — checklist (verify by hand on a Mac):
    ///  1. MKV with 2+ embedded text tracks: pick each in turn while playing → video keeps playing, no freeze.
    ///  2. Same while paused → picture stays, subtitle appears/changes after the next frame.
    ///  3. Nimbus (external) subtitle with a web-player offset → offset applied; switching back to built-in → 0.
    ///  4. "Off" → no subtitles, menu shows Off selected; S key toggles on/off.
    ///  5. Open the menu before the file has loaded → "Loading…" row, then tracks appear without reopening.
    /// Everything here is asynchronous: the main thread never waits on mpv while it refresh-seeks the stream.
    func selectSubtitle(_ id: Int?, remember: Bool = true) {
        guard let id else {
            mpv?.selectTrack("sid", id: nil)
            if remember { UserDefaults.standard.set(false, forKey: "subtitlesOn") }
            return
        }
        let track = subtitleTracks.first(where: { $0.id == id })
        if let track {
            applyTrackStyle(track)
        }
        mpv?.selectTrack("sid", id: id)
        if remember { UserDefaults.standard.set(true, forKey: "subtitlesOn") }
        // External Nimbus subtitles keep the timing offset you set in the web player; built-in tracks start at 0.
        let off = track.flatMap { externalSubOffsets[$0.title ?? $0.label] } ?? 0
        mpv?.set("sub-delay", double: off)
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
    private var subMargin: Int = SubtitlePlacement.defaultMarginUnits
    private var subMarginTimer: Timer?
    private var videoAspect: Double?

    func setSubtitleMode(_ mode: SubtitleMode) {
        guard mode != subtitleMode else { return }
        subtitleMode = mode
        SubtitleMode.current = mode
        for (k, v) in subtitleStyle.mpvProperties(mode: mode) where k != "sub-margin-y" { mpv?.set(k, v) }
        lastSubPos = 100; lastStyleOverrides = ""; styledTrack = nil   // mpvProperties reset both
        if let t = subtitleTracks.first(where: \.selected) {
            applyTrackStyle(t)
        }
        mpv?.set("sub-margin-y", String(subMargin))
    }

    /// Per-track styling options (override level, video data, height) for the track in use.
    private func applyTrackStyle(_ t: MediaTrack) {
        let sameTrack = styledTrack?.id == t.id
        styledTrack = t
        for (k, v) in SubtitlePlacement.trackOptions(mode: subtitleMode, codec: t.codec, title: t.title,
                                                     cropActive: encodedCrop != nil && viewMode != .original) {
            mpv?.setAsync(k, v)
        }
        if !sameTrack { assHeader = nil }
        if subtitleMode == .original, SubtitlePlacement.isASS(codec: t.codec), !SubtitlePlacement.isTypesetTitle(t.title) {
            // File's own: keep the track's look, put its dialogue at Nimbus height. Needs the script header.
            let id = t.id
            mpv?.readStrings(["sid", "sub-ass-extradata"]) { [weak self] v in
                // Only trust the header once mpv has actually switched to this track.
                guard let self, self.styledTrack?.id == id, v["sid"] == String(id) else { return }
                self.assHeader = ASSHeader.parse(v["sub-ass-extradata"] ?? "")
                self.applyASSStyleOverrides()
                self.updateSubPos()
            }
        } else {
            applyASSStyleOverrides()
        }
        updateSubPos()
    }

    /// The track the styling options were last applied for, and its parsed ASS header (File's own mode only).
    private var styledTrack: MediaTrack?
    private var assHeader: ASSHeader?
    private var lastStyleOverrides = ""
    private var styleOverrideTimer: Timer?

    /// File's own mode: MarginV of the dialogue styles = Nimbus default height, minus the slider's "lower" half.
    /// (Changing `sub-ass-style-overrides` makes mpv rebuild the track, so it's only re-sent when the value changes.)
    private func applyASSStyleOverrides() {
        var value = ""
        if subtitleMode == .original, let h = assHeader, !h.dialogueStyles.isEmpty {
            value = h.styleOverrides(fraction: SubtitlePlacement.baseFraction + min(subtitleRaise, 0) / 100)
        }
        guard value != lastStyleOverrides else { return }
        lastStyleOverrides = value
        mpv?.setAsync("sub-ass-style-overrides", value)
    }

    /// `sub-pos` for the track in use: picture subtitles and File's-own ASS dialogue move with it (live, no
    /// rebuild); everything else is placed with `sub-margin-y` and keeps 100.
    private func targetSubPos() -> Double {
        guard let t = styledTrack else { return 100 }
        let size = window?.contentLayoutRect.size ?? CGSize(width: 1280, height: 800)
        let w = Double(size.width), h = Double(size.height)
        let aspect = ViewMode.effectiveAspect(videoAspect, mode: viewMode, windowAspect: w / max(h, 1))
        if SubtitlePlacement.isBitmap(codec: t.codec) {
            return SubtitlePlacement.bitmapSubPos(windowWidth: w, windowHeight: h, videoAspect: aspect,
                                                  controlsVisible: controlsVisible, userRaisePercent: subtitleRaise)
        }
        if subtitleMode == .original, SubtitlePlacement.isASS(codec: t.codec), !SubtitlePlacement.isTypesetTitle(t.title) {
            return SubtitlePlacement.assSubPos(windowWidth: w, windowHeight: h, videoAspect: aspect,
                                               controlsVisible: controlsVisible, userRaisePercent: subtitleRaise)
        }
        return 100
    }

    private var lastSubPos: Double = 100
    private func updateSubPos() {
        var v = (targetSubPos() * 10).rounded() / 10
        if !v.isFinite { v = 100 }
        v = min(max(v, SubtitlePlacement.minSubPos), 110)
        guard v != lastSubPos else { return }
        lastSubPos = v
        mpv?.set("sub-pos", String(format: "%.1f", v))
    }

    /// Distance of the dialogue from the bottom of the picture (mpv `sub-margin-y`). `sub-pos` stays at 100
    /// (except picture subtitles and File's-own ASS dialogue, see `targetSubPos`).
    private func targetSubMargin() -> Int {
        let size = window?.contentLayoutRect.size ?? CGSize(width: 1280, height: 800)
        return SubtitlePlacement.marginY(windowWidth: Double(size.width), windowHeight: Double(size.height),
                                         videoAspect: ViewMode.effectiveAspect(videoAspect, mode: viewMode,
                                                                               windowAspect: Double(size.width / max(size.height, 1))),
                                         controlsVisible: controlsVisible,
                                         raisePercent: subtitleStyle.raise,
                                         userRaisePercent: subtitleRaise)
    }

    /// Position slider: moves the subtitles straight away (no glide, so dragging previews live) and remembers it.
    func setSubtitleRaise(_ percent: Double) {
        let v = min(max(percent.rounded(), SubtitlePlacement.minUserRaisePercent), SubtitlePlacement.maxUserRaisePercent)
        guard v != subtitleRaise else { return }
        subtitleRaise = v
        UserDefaults.standard.set(v, forKey: Self.subtitleRaiseKey)
        subMarginTimer?.invalidate(); subMarginTimer = nil
        subMargin = targetSubMargin()
        mpv?.set("sub-margin-y", String(subMargin))
        updateSubPos()
        // File's own ASS: the "lower" half changes MarginV (a track rebuild) — only once the slider settles.
        styleOverrideTimer?.invalidate()
        styleOverrideTimer = Timer.scheduledTimer(withTimeInterval: 0.35, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.applyASSStyleOverrides() }
        }
        poke()
    }

    private func refreshVideoAspect() {
        mpv?.readStrings(["video-params/aspect", "dwidth", "dheight"]) { [weak self] v in
            guard let self else { return }
            var a = Double(v["video-params/aspect"] ?? "")
            if a == nil, let w = Double(v["dwidth"] ?? ""), let h = Double(v["dheight"] ?? ""), h > 0 { a = w / h }
            if let a, a > 0.1, a != self.videoAspect, self.encodedCrop == nil || self.viewMode == .original {
                self.videoAspect = a
                self.updateSubtitlePosition()
            }
        }
    }

    private var marginFrom = 0
    private var marginTo = 0
    private var marginStep = 0
    private static let marginSteps = 8

    /// Glides the subtitles up when the control bar appears and back down when it hides (~0.2 s).
    private func updateSubtitlePosition() {
        updateSubPos()
        let target = targetSubMargin()
        guard target != subMargin else { return }
        subMarginTimer?.invalidate()
        marginFrom = subMargin
        marginTo = target
        marginStep = 0
        subMarginTimer = Timer.scheduledTimer(withTimeInterval: 0.025, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.marginTick() }
        }
    }

    private func marginTick() {
        marginStep += 1
        let t = min(1, Double(marginStep) / Double(Self.marginSteps))
        let eased = 1 - pow(1 - t, 3)
        let value = Int((Double(marginFrom) + Double(marginTo - marginFrom) * eased).rounded())
        if value != subMargin {
            subMargin = value
            mpv?.set("sub-margin-y", String(value))
        }
        if t >= 1 { subMarginTimer?.invalidate(); subMarginTimer = nil }
    }

    // MARK: debug HUD (⌥⌘D)

    private var debugTimer: Timer?

    func toggleDebugHUD() {
        showDebugHUD.toggle()
        debugTimer?.invalidate()
        debugTimer = nil
        guard showDebugHUD else { return }
        refreshDebug()
        debugTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refreshDebug() }
        }
    }

    private func refreshDebug() {
        let names = ["sub-pos", "sub-margin-y", "sub-ass-override", "sub-scale", "sub-scale-by-window", "sub-use-margins",
                     "sub-font-size", "sub-ass-use-video-data", "sub-ass-style-overrides", "video-crop", "osd-dimensions/w",
                     "osd-dimensions/h", "osd-dimensions/mt", "osd-dimensions/mb", "osd-dimensions/ml", "osd-dimensions/mr",
                     "video-params/w", "video-params/h", "video-params/aspect", "current-tracks/sub/codec",
                     "current-tracks/sub/title", "current-tracks/sub/lang", "sid", "sub-delay", "mpv-version"]
        mpv?.readStrings(names) { [weak self] v in
            guard let self else { return }
            let win = self.window?.contentLayoutRect.size ?? .zero
            var lines = names.map { "\($0): \(v[$0] ?? "–")" }
            lines.append(String(format: "window: %.0f × %.0f pt, controls: %@, mode: %@, target margin: %d",
                                win.width, win.height, self.controlsVisible ? "shown" : "hidden",
                                self.subtitleMode.label, self.targetSubMargin()))
            lines.append("aspect used: \(self.videoAspect.map { String(format: "%.4f", $0) } ?? "unknown")")
            if let geo = self.videoView?.geometryDescription { lines.append(geo) }
            if let mt = Double(v["osd-dimensions/mt"] ?? ""), let mb = Double(v["osd-dimensions/mb"] ?? "") {
                lines.append(String(format: "bars top/bottom: %.0f / %.0f px %@", mt, mb, abs(mt - mb) <= 1 ? "(centred)" : "(UNEVEN)"))
            }
            if let ml = Double(v["osd-dimensions/ml"] ?? ""), let mr = Double(v["osd-dimensions/mr"] ?? "") {
                lines.append(String(format: "bars left/right: %.0f / %.0f px %@", ml, mr, abs(ml - mr) <= 1 ? "(centred)" : "(UNEVEN)"))
            }
            lines.append("source: \(self.sourceKind.rawValue)  id: \(self.item.id)")
            lines.append("load: " + (self.loadTimings.isEmpty ? "–" : self.loadTimings.map { String(format: "%@ %.2fs", $0.0, $0.1) }.joined(separator: " · ")) + (self.loading ? "  (still loading)" : ""))
            lines.append("black bars: \(self.barsStatus)")
            lines.append(String(format: "cache: %.1f s ahead, until %.1f s, buffering: %@%@", self.cacheSeconds, self.cachedUntil,
                                self.buffering ? "yes" : "no", self.cachePercent.map { " (\($0)%)" } ?? ""))
            let mk = self.markers
            func f(_ d: Double?) -> String { d.map { String(format: "%.1f", $0) } ?? "–" }
            lines.append("markers: \(self.markersFetchLog) intro \(f(mk.introStart))–\(f(mk.introEnd)) recap \(f(mk.recapStart))–\(f(mk.recapEnd)) credits \(f(mk.creditsStart)) cue \(f(self.creditsCue))")
            lines.append(self.markerWhy)
            self.debugLines = lines
        }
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

    /// Intro range: detected markers first, then the times set by hand in the Nimbus editor.
    private var introRange: (Double, Double)? {
        if let s = markers.introStart, let e = markers.introEnd, e > s { return (s, e) }
        if let r = item.editorIntro { return (r.lowerBound, r.upperBound) }
        return nil
    }

    /// Detected markers tend to land a second or two after the intro / credits really start (the fingerprint only
    /// matches once the music is loud enough), so the buttons show a little early. Same values as the web player
    /// and Android (API_NOTES.md "Skip Intro / Next Episode timing").
    static let introLead = 2.5
    static let creditsLead = 4.0

    var skipLabel: String? {
        if let s = markers.recapStart, let e = markers.recapEnd, position >= s - Self.introLead, position < e - 1 { return "Skip Recap" }
        if let r = introRange, position >= r.0 - Self.introLead, position < r.1 - 1 { return "Skip Intro" }
        return nil
    }

    func skip() {
        if let s = markers.recapStart, let e = markers.recapEnd, position >= s - Self.introLead, position < e { seek(to: e); return }
        if let r = introRange { seek(to: r.1) }
    }

    /// When the "Next Episode" card appears: the detected credits start, otherwise the later of
    /// "last 60 s" and "92 % through" — never as late as the old last-30-s fallback.
    var creditsCue: Double? {
        guard duration > 60 else { return nil }
        if let c = markers.creditsStart, c > duration * 0.5, c < duration - 1 { return max(duration * 0.5, c - Self.creditsLead) }
        return max(duration - 60, duration * 0.92)
    }

    var inCredits: Bool {
        guard let start = creditsCue else { return false }
        return position >= start && position < duration - 0.5
    }

    /// One HUD line saying why Skip Intro / Next Episode is or isn't on screen right now.
    var markerWhy: String {
        let p = String(format: "%.1f", position)
        if let l = skipLabel { return "skip: showing \(l) at \(p)" }
        if let r = introRange {
            if position < r.0 - 0.5 { return String(format: "skip: intro in %.1f s", r.0 - 0.5 - position) }
            return "skip: intro over (\(p))"
        }
        let cue = creditsCue.map { String(format: "%.1f", $0) } ?? "–"
        let next = !hasNext ? "no next ep" : creditsDismissed ? "dismissed" : inCredits ? "next ep showing" : "next ep at \(cue)"
        return "skip: no intro marker\(markers.pending ? " yet (server still detecting)" : "") · \(next)"
    }

    /// Shows / hides the Next Episode card. Nothing here ever starts the next episode: only the card's button,
    /// the Episodes panel or the next-episode key do. Seeking back before the credits brings the card back.
    private func checkMarkers() {
        if !inCredits && !atEnd { creditsDismissed = false }
        let want = hasNext && !creditsDismissed && (inCredits || atEnd)
        if want != showNextCard { showNextCard = want }
    }

    private func cancelCountdown() {
        showNextCard = false
    }

    /// "Watch Credits": just hides the card.
    func watchCredits() {
        creditsDismissed = true
        showNextCard = false
    }

    // MARK: episodes panel

    struct EpisodeProgress: Equatable {
        var position: Double
        var duration: Double
        var finished: Bool
        var fraction: Double { duration > 0 ? min(1, max(0, position / duration)) : 0 }
    }

    struct EpisodeEntry: Identifiable {
        let index: Int          // position in `request.items`
        let item: PlayItem
        var id: Int { index }
    }

    /// The Episodes button and panel only exist for shows.
    var hasEpisodes: Bool { item.season != nil && item.episode != nil }

    /// Seasons in the queue, in order, Specials (season 0) last.
    var episodeSeasons: [Int] {
        var seen = Set<Int>(), out: [Int] = []
        for it in request.items { if let s = it.season, seen.insert(s).inserted { out.append(s) } }
        return out.filter { $0 != 0 } + out.filter { $0 == 0 }
    }

    /// The season the panel is listing: the one you picked, else the playing episode's.
    var shownEpisodeSeason: Int { episodeSeason ?? item.season ?? episodeSeasons.first ?? 1 }

    /// (index into `request.items`, item) for every episode of a season.
    func episodes(inSeason season: Int) -> [EpisodeEntry] {
        var out: [EpisodeEntry] = []
        for (i, it) in request.items.enumerated() where it.season == season { out.append(EpisodeEntry(index: i, item: it)) }
        return out
    }

    static func seasonName(_ season: Int) -> String { season == 0 ? "Specials" : "Season \(season)" }

    /// Watched fraction (0…1) and finished flag for a row: this session's position if any, else what the page sent.
    func episodeProgress(for it: PlayItem) -> (fraction: Double, finished: Bool) {
        if it.id == item.id, duration > 0 { return (min(1, max(0, position / duration)), false) }
        if let p = sessionProgress[it.id] { return (p.finished ? 1 : p.fraction, p.finished) }
        return (it.watchedFraction, it.watched)
    }

    func toggleEpisodes() {
        guard hasEpisodes else { return }
        if !showEpisodes { episodeSeason = item.season }
        showEpisodes.toggle()
        poke()
    }

    /// ↑/↓ in the panel: move the highlight within the listed season (starts from the playing episode).
    func moveEpisodeSelection(by delta: Int) {
        let rows = episodes(inSeason: shownEpisodeSeason).map { $0.index }
        guard !rows.isEmpty else { return }
        let from = episodeSelection ?? request.current
        let at = rows.firstIndex(of: from) ?? (delta > 0 ? -1 : rows.count)
        episodeSelection = rows[min(rows.count - 1, max(0, at + delta))]
    }

    /// Return in the panel: play the highlighted episode.
    func activateEpisodeSelection() {
        if let sel = episodeSelection { playEpisode(at: sel) }
    }

    /// Switch to another episode without leaving the player. The current position is saved first.
    func playEpisode(at index: Int) {
        guard request.items.indices.contains(index) else { return }
        guard index != request.current else { showEpisodes = false; return }
        cancelCountdown()
        reportProgress("pause")
        let target = request.items[index]
        var start = target.resumeAt ?? 0
        if let p = sessionProgress[target.id] { start = (p.finished || p.fraction >= 0.95) ? 0 : p.position }
        request.current = index
        request.start = start
        showEpisodes = false
        loadCurrent(start: start)
        poke()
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
        guard finishedItemId != item.id else { return }
        finishedItemId = item.id
        reportProgress("ended", forcePosition: duration)
        // never moves on by itself: with another episode queued the Next Episode card stays up until it is pressed
        if hasNext {
            creditsDismissed = false
            showNextCard = true
        } else {
            close()
        }
    }

    /// Markers come from `GET /api/markers?id=<video id>` — the same id the web player uses (the library-relative
    /// path). Polls every 5 s while the server is still detecting them (`pending`), retries on network errors,
    /// and gives up after ~20 minutes.
    // MARK: progress-bar previews

    /// The server's preview pictures for this video (/api/previews): one every `interval` s, tiled into sheets.
    struct Previews: Equatable {
        let interval: Double, cols: Int, rows: Int, w: Int, h: Int, count: Int
        let sheets: [URL]
    }
    @Published private(set) var previews: Previews?
    /// sheets loaded so far (index → picture); published so the bar redraws when one arrives
    @Published private(set) var previewSheets: [Int: CGImage] = [:]
    private var previewTask: Task<Void, Never>?
    private var sheetLoads = Set<Int>()

    private func fetchPreviews() {
        previewTask?.cancel()
        previews = nil; previewSheets = [:]; sheetLoads = []
        guard let baseURL else { return }
        let id = item.id
        let next = nextItem?.id
        previewTask = Task { [weak self] in
            for _ in 0..<180 {
                var q = "api/previews?v=\(HTTP.queryEscape(id))"
                if let next { q += "&next=\(HTTP.queryEscape(next))" }
                guard let url = URL(string: q, relativeTo: baseURL) else { return }
                let json = await HTTP.getJSON(url)
                guard let self, !Task.isCancelled, self.item.id == id else { return }
                guard let json else { return }
                if (json["ready"] as? Bool) == true,
                   let iv = (json["interval"] as? NSNumber)?.doubleValue, iv > 0,
                   let cols = (json["cols"] as? NSNumber)?.intValue, let rows = (json["rows"] as? NSNumber)?.intValue,
                   let w = (json["w"] as? NSNumber)?.intValue, let h = (json["h"] as? NSNumber)?.intValue,
                   let count = (json["count"] as? NSNumber)?.intValue, count > 0,
                   let sheets = json["sheets"] as? [String], !sheets.isEmpty {
                    self.previews = Previews(interval: iv, cols: cols, rows: rows, w: w, h: h, count: count,
                                             sheets: sheets.compactMap { URL(string: $0, relativeTo: baseURL) })
                    self.loadSheet(0)
                    return
                }
                if (json["pending"] as? Bool) != true { return }
                try? await Task.sleep(nanoseconds: 8_000_000_000)
            }
        }
    }

    private func loadSheet(_ n: Int) {
        guard let p = previews, n >= 0, n < p.sheets.count, !sheetLoads.contains(n) else { return }
        sheetLoads.insert(n)
        let id = item.id
        Task { [weak self] in
            guard let data = await HTTP.getData(p.sheets[n]),
                  let src = CGImageSourceCreateWithData(data as CFData, nil),
                  let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { self?.sheetLoads.remove(n); return }
            guard let self, self.item.id == id else { return }
            self.previewSheets[n] = img
            // the neighbours too, so dragging across a sheet boundary doesn't flash empty
            self.loadSheet(n + 1); self.loadSheet(n - 1)
        }
    }

    /// The preview picture for second `t`, or nil while it (or its sheet) isn't here yet.
    func previewImage(at t: Double) -> CGImage? {
        guard let p = previews else { return nil }
        let i = min(max(Int(t / p.interval), 0), p.count - 1)
        let per = p.cols * p.rows
        let sheet = i / per, k = i % per
        guard let img = previewSheets[sheet] else { loadSheet(sheet); return nil }
        return img.cropping(to: CGRect(x: (k % p.cols) * p.w, y: (k / p.cols) * p.h, width: p.w, height: p.h))
    }

    private func fetchMarkers() {
        markerTask?.cancel()
        guard let baseURL else { markersFetchLog = "no server"; return }
        let id = item.id
        markerTask = Task { [weak self] in
            var failures = 0
            for attempt in 0..<600 {
                guard let url = URL(string: "api/markers?id=\(HTTP.queryEscape(id))", relativeTo: baseURL) else { return }
                let json = await HTTP.getJSON(url)
                guard let self, !Task.isCancelled, self.item.id == id else { return }
                guard let json else {
                    failures += 1
                    self.markersFetchLog = "request failed ×\(failures) (id \(id))"
                    if failures >= 6 { return }
                    try? await Task.sleep(nanoseconds: 5_000_000_000)
                    continue
                }
                if let err = json["error"] as? String {
                    self.markersFetchLog = "server error: \(err) (id \(id))"
                    return
                }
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
                if m != self.markers { self.markers = m }
                let src = (json["source"] as? String) ?? "?"
                self.markersFetchLog = "\(src)\(m.pending ? " (pending, poll \(attempt + 1))" : "")"
                if !m.pending { return }
                // 2 s while the server is still detecting: the intro is usually published within seconds of starting
                try? await Task.sleep(nanoseconds: 2_000_000_000)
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
                if let res, !res.isEmpty { self.sourceResLabel = res }
                self.hdrLabel = [res, hdr].compactMap { $0 }.joined(separator: " · ")
            }
            self.refreshTracks()
        }
    }

    /// Subtitle files Nimbus keeps next to the video (downloads), already added to mpv for this item (by URL path).
    private var addedExternalSubs: Set<String> = []

    private func addExternalSubtitles() {
        addedExternalSubs = []
        for sub in item.subtitles { addExternalSub(sub, select: false) }
        for sub in streamSubs { addExternalSub(sub, select: false) }   // a converted stream has no built-in tracks
        // The page's copy of the list can be stale (a subtitle downloaded since it loaded): ask the server too.
        if let baseURL, let url = URL(string: "api/subs/list?video=\(HTTP.queryEscape(item.path))", relativeTo: baseURL) {
            let path = item.path
            Task { [weak self] in
                guard let json = await HTTP.getJSON(url) else { return }
                guard let self, self.item.path == path else { return }
                for sub in SubFinderAPI.files(json["subtitles"], baseURL: baseURL) { self.addExternalSub(sub, select: false) }
            }
        }
        if UserDefaults.standard.bool(forKey: "subtitlesOn") {
            Task { @MainActor [weak self] in
                try? await Task.sleep(nanoseconds: 600_000_000)
                guard let self else { return }
                if let english = TrackOrdering.subtitles(self.subtitleTracks, preferred: [self.audioPrefs.subLang]).top.first ?? self.subtitleTracks.first {
                    self.selectSubtitle(english.id)
                }
            }
        }
    }

    /// Adds one Nimbus subtitle file to mpv once ("auto" = without switching it on, "select" = switch to it).
    private func addExternalSub(_ sub: SubtitleFile, select: Bool) {
        let key = sub.url.path
        externalSubOffsets[sub.label] = sub.offset
        guard !addedExternalSubs.contains(key) else { return }
        addedExternalSubs.insert(key)
        mpv?.command(["sub-add", MediaProxy.shared.playable(sub.url).absoluteString, select ? "select" : "auto", sub.label, sub.lang])
        if select {
            UserDefaults.standard.set(true, forKey: "subtitlesOn")
            mpv?.set("sub-delay", double: sub.offset)
        }
    }

    // MARK: download subtitles (Subtitles tab → Download subtitles…)

    /// Searches OpenSubtitles / SubDL (whichever keys are set in Settings) for this film or episode.
    /// Built-in tracks are never touched; the download is saved next to the video so it's there next time too.
    func openSubtitleFinder() {
        guard let baseURL, let url = URL(string: "api/subs/search?video=\(HTTP.queryEscape(item.path))", relativeTo: baseURL) else {
            subFinder = .failed("The Nimbus server isn't running."); return
        }
        let path = item.path
        subFinder = .searching
        Task { [weak self] in
            let (json, status) = await SubFinderAPI.request(url)
            guard let self, self.item.path == path, self.subFinder == .searching else { return }
            self.subFinder = SubFinderAPI.searchState(json, status: status)
        }
    }

    func closeSubtitleFinder() { subFinder = .closed }

    // MARK: quality (convert while streaming)

    /// Switches between the file itself and a smaller version converted by the server as it plays; keeps the position.
    func setStreamQuality(_ q: StreamQuality) {
        guard q != streamQuality, !closed else { return }
        let previous = streamQuality
        if q == .auto {
            // carry on from the step playing now when it's one of Auto's (no reload); else start in the middle
            autoStep = StreamQuality.autoLadder.contains(previous) && isConverting ? previous : .p720
            autoStalls = []; autoCeiling = nil
            if ladder.isEmpty { autoTop = nil }
        }
        // Same adaptive session: just switch variants (the picture never stops).
        if ladderSelect(q == .auto ? autoStep : q) {
            streamQuality = q
            autoLastSwitch = Date(); autoQuietUntil = Date().addingTimeInterval(10)
            showOSD(q == .auto ? "Quality: Auto" : "Quality: \(q.label)")
            return
        }
        if q == .original { streamAudio = nil; streamBurn = nil; streamAudioTracks = []; streamPictureSubs = [] }
        streamQuality = q
        showOSD(q == .original ? "Original quality" : "Quality: \(q.label)")
        restartStream()
    }

    /// Starts the current film again at the same position (new quality, sound track or picture subtitle).
    /// While something is playing, the switch is quiet: the current stream keeps playing until the new one's first
    /// pieces exist on the server, then mpv swaps to it at the same moment (no loading screen, no spinner — only the
    /// Quality badge says "Switching…"). This also covers servers without an adaptive ladder.
    private func restartStream() {
        let at = max(0, position)
        let canSoft = !loading && errorText == nil && duration > 0 && !closed && baseURL != nil
        guard canSoft else {
            if let old = streamSession, let base = baseURL { StreamAPI.stop(baseURL: base, session: old) }
            streamSession = nil
            loadCurrent(start: at)
            return
        }
        softSwitch()
    }

    private func softSwitch() {
        switchTask?.cancel()
        awaitingSwapFrame = false
        switching = true
        let current = item
        let oldSession = streamSession
        let quality = streamQuality == .auto ? autoStep : streamQuality
        let wantAudio = streamAudio, wantBurn = streamBurn
        let adaptive = StreamQuality.autoLadder.contains(quality) && wantBurn == nil
        switchTask = Task { [weak self] in
            guard let self, let base = self.baseURL else { return }
            var prepared: StreamStart? = nil
            if quality != .original {
                let (s, refusal) = await StreamAPI.start(baseURL: base, video: current.path, quality: quality,
                                                         start: self.position, client: self.streamClient,
                                                         audio: wantAudio, burn: wantBurn, adaptive: adaptive, direct: nil)
                guard !Task.isCancelled, self.item.id == current.id, !self.closed else {
                    if let s, !s.session.isEmpty { StreamAPI.stop(baseURL: base, session: s.session) }
                    return
                }
                guard let s, !s.directAuto else {
                    self.switching = false
                    self.showOSD(refusal ?? "Couldn't convert right now — still playing this version")
                    return
                }
                // Keep watching the old stream until the server has the first pieces of the new one.
                let want = s.renditions.first(where: { $0.id == quality.rawValue })
                let ready = await StreamAPI.waitReady(s.url, timeout: 30,
                                                      preferBandwidth: want?.bandwidth ?? want.map { Int($0.kbps * 1250) })
                guard !Task.isCancelled, self.item.id == current.id, !self.closed else {
                    StreamAPI.stop(baseURL: base, session: s.session)
                    return
                }
                guard ready else {
                    StreamAPI.stop(baseURL: base, session: s.session)
                    self.switching = false
                    self.showOSD("\(quality.label) isn't ready yet — still playing this version")
                    return
                }
                prepared = s
            }
            if let oldSession, oldSession != prepared?.session { StreamAPI.stop(baseURL: base, session: oldSession) }
            self.streamSession = nil
            self.loadCurrent(start: self.position, prepared: prepared, quiet: true)
        }
    }

    /// Row title in the Quality tab: "Auto (720p)" while Auto is on.
    func qualityTitle(_ q: StreamQuality) -> String {
        q == .auto && streamQuality == .auto && isConverting ? "Auto · \(autoStep.label)" : q.label
    }

    /// While converting, the stream carries one sound track: choosing another starts it again at this position.
    func selectStreamAudio(_ index: Int) {
        guard isConverting, streamAudio ?? 0 != index, !closed else { return }
        streamAudio = index
        showOSD("Changing sound track…")
        restartStream()
    }

    /// Picture subtitles (Blu-ray / DVD style) are drawn into a converted picture by the server. nil = off.
    func selectStreamPictureSub(_ index: Int?) {
        guard isConverting, streamBurn != index, !closed else { return }
        streamBurn = index
        if index != nil { selectSubtitle(nil) }
        showOSD(index == nil ? "Picture subtitles off" : "Adding subtitles to the picture…")
        restartStream()
    }

    var streamBurnIndex: Int? { streamBurn }

    /// Auto: watch the buffer and move one step at a time. Down quickly when playback stalls, up slowly when the
    /// buffer has stayed full; a step that fails right after moving up is not tried again for five minutes.
    private func autoTick() {
        if streamQuality == .auto, autoDirect, !closed { watchDirectAuto(); return }
        guard streamQuality == .auto, isConverting, !closed else { return }
        let now = Date()
        var ladder = StreamQuality.autoLadder
        if let top = autoTop, let t = ladder.firstIndex(of: top) { ladder = Array(ladder[...t]) }
        guard let i = ladder.firstIndex(of: autoStep) else { return }
        if paused || now < autoQuietUntil {
            autoStallStart = nil
            autoGoodSince = nil
            return
        }
        // going down
        if pausedForCache && !isSeeking {
            if autoStallStart == nil { autoStallStart = now; autoStalls.append(now) }
        } else {
            autoStallStart = nil
        }
        autoStalls.removeAll { now.timeIntervalSince($0) > 45 }
        let longStall = autoStallStart.map { now.timeIntervalSince($0) > 4 } ?? false
        if (longStall || autoStalls.count >= 2), i > 0 {
            if now.timeIntervalSince(autoLastSwitch) < 120 {
                autoCeiling = ladder[i - 1]
                autoCeilingUntil = now.addingTimeInterval(300)
            }
            autoMove(to: ladder[i - 1])
            return
        }
        // going up
        if cacheSeconds >= 18 && !pausedForCache {
            if autoGoodSince == nil { autoGoodSince = now }
        } else if cacheSeconds < 8 {
            autoGoodSince = nil
        }
        guard let good = autoGoodSince, now.timeIntervalSince(good) > 40, now.timeIntervalSince(autoLastSwitch) > 60,
              i < ladder.count - 1 else { return }
        let next = ladder[i + 1]
        if let cap = autoCeiling, now < autoCeilingUntil, let c = ladder.firstIndex(of: cap), i + 1 > c { return }
        if autoFillKbps > 0 && autoFillKbps < next.kbps * 1.3 { return }      // the buffer never filled fast enough for it
        autoMove(to: next)
    }

    /// Auto at home playing the file itself: two rebuffers within a minute, or one longer than 2 s, and it moves to the
    /// server's converted ladder from this position (one reload; from then on steps switch without reloading).
    private func watchDirectAuto() {
        let now = Date()
        if paused || now < autoQuietUntil { autoStallStart = nil; return }
        if pausedForCache && !isSeeking {
            if autoStallStart == nil { autoStallStart = now; autoStalls.append(now) }
        } else {
            autoStallStart = nil
        }
        autoStalls.removeAll { now.timeIntervalSince($0) > 60 }
        let long = autoStallStart.map { now.timeIntervalSince($0) > 2 } ?? false
        guard long || autoStalls.count >= 2 else { return }
        autoDirect = false
        autoFellBackFor = item.id
        autoStalls = []; autoStallStart = nil
        autoStep = .p1080
        showOSD("Auto: switching to a smoother stream")
        restartStream()
    }

    private func autoMove(to q: StreamQuality) {
        guard q != autoStep else { return }
        autoStep = q
        autoStalls = []
        if ladderSelect(q) {                  // seamless: another variant of the same session
            autoLastSwitch = Date(); autoQuietUntil = Date().addingTimeInterval(10)
            return
        }
        showOSD("Auto: \(q.label)")
        restartStream()
    }

    func downloadSubtitle(_ result: SubSearchResult) {
        guard let baseURL, let url = URL(string: "api/subs/download", relativeTo: baseURL) else { return }
        let path = item.path
        let previous = subFinder
        subFinder = .downloading(result)
        Task { [weak self] in
            let body: [String: Any] = ["video": path, "id": result.id, "lang": result.lang, "hashMatch": result.hashMatch]
            let (json, status) = await SubFinderAPI.request(url, body: body)
            guard let self, self.item.path == path else { return }
            guard status == 200, let json, json["ok"] as? Bool == true else {
                let msg = (json?["error"] as? String) ?? "That download didn't work — try another one."
                if case .results(let list, _) = previous { self.subFinder = .results(list, note: "⚠️ " + msg) }
                else { self.subFinder = .failed(msg) }
                return
            }
            let saved = (json["saved"] as? String) ?? ""
            for p in (json["removed"] as? [String]) ?? [] { self.removeExternalSub(serverPath: p) }
            let files = SubFinderAPI.files(json["subtitles"], baseURL: baseURL)
            let mine = files.first { !saved.isEmpty && $0.url.path.hasSuffix("/" + (saved.split(separator: "/").last.map(String.init) ?? "\u{0}")) } ?? files.last
            for f in files where f.url.path != mine?.url.path { self.addExternalSub(f, select: false) }
            if let mine {
                self.addExternalSub(mine, select: true)
                self.showOSD("\(mine.label) subtitles added")
                if !result.hashMatch, !saved.isEmpty { self.followAutosync(serverPath: saved, label: mine.label) }
            }
            self.subFinder = .closed
        }
    }

    /// One-per-video mode replaces earlier downloads on the server: drop them from mpv too.
    private func removeExternalSub(serverPath: String) {
        let name = serverPath.split(separator: "/").last.map(String.init) ?? serverPath
        let escaped = name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name
        guard let key = addedExternalSubs.first(where: { $0.hasSuffix("/" + name) || $0.hasSuffix("/" + escaped) }) else { return }
        addedExternalSubs.remove(key)
        mpv?.readTracks { [weak self] list in
            guard let self else { return }
            for t in list where t["type"] == "sub" && t["external"] == "yes" {
                if let file = t["external-filename"], file.hasSuffix(name) || file.hasSuffix(escaped), let id = t["id"] {
                    self.mpv?.command(["sub-remove", id])
                }
            }
        }
    }

    /// The server lines a new download up with the speech in the background; apply its timing when it's done.
    private func followAutosync(serverPath: String, label: String) {
        guard let baseURL, let url = URL(string: "api/subs/syncstatus?path=\(HTTP.queryEscape(serverPath))", relativeTo: baseURL) else { return }
        let itemPath = item.path
        Task { [weak self] in
            for _ in 0..<60 {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                guard let self, !self.closed, self.item.path == itemPath else { return }
                guard let st = await HTTP.getJSON(url) else { continue }
                let state = st["state"] as? String ?? ""
                if state == "running" { continue }
                if state == "done", let off = (st["offset"] as? NSNumber)?.doubleValue {
                    self.externalSubOffsets[label] = off
                    if self.subtitleTracks.first(where: \.selected).map({ ($0.title ?? $0.label) == label }) == true {
                        self.mpv?.set("sub-delay", double: off)
                    }
                    if abs(off) >= 0.05 { self.showOSD(String(format: "Subtitles synced to the audio (%+.1fs)", off)) }
                }
                return
            }
        }
    }

    private var tracksRefreshPending = false

    /// Coalesces bursts of track-list/aid/sid change events and reads the list off the main thread.
    private func refreshTracks() {
        guard let mpv, !tracksRefreshPending else { return }
        tracksRefreshPending = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in
            guard let self else { return }
            mpv.readTracks { [weak self] list in
                guard let self else { return }
                self.tracksRefreshPending = false
                self.applyTracks(list)
            }
        }
    }

    private func applyTracks(_ list: [[String: String]]) {
        var audio: [MediaTrack] = []
        var subs: [MediaTrack] = []
        // Adaptive session: every variant shows up as its own video + sound track. Remember them for switching and
        // list only the sound of the variant playing (they're all the same sound track).
        var playingBW: Int?
        if !ladder.isEmpty {
            ladderVideo = list.compactMap { (t: [String: String]) -> (id: Int, bw: Int)? in
                guard t["type"] == "video", let id = Int(t["id"] ?? "") else { return nil }
                return (id: id, bw: Int(t["hls-bitrate"] ?? "") ?? 0)
            }
            ladderAudio = list.compactMap { (t: [String: String]) -> (id: Int, bw: Int)? in
                guard t["type"] == "audio", let id = Int(t["id"] ?? "") else { return nil }
                return (id: id, bw: Int(t["hls-bitrate"] ?? "") ?? 0)
            }
            playingBW = list.first { $0["type"] == "video" && $0["selected"] == "yes" }.flatMap { Int($0["hls-bitrate"] ?? "") }
            if let want = ladderWant { ladderWant = nil; _ = ladderSelect(want) }
        }
        for t in list {
            guard let type = t["type"], let id = Int(t["id"] ?? "") else { continue }
            if type == "audio", let bw = playingBW, bw > 0, let tb = Int(t["hls-bitrate"] ?? ""), tb > 0, tb != bw,
               t["selected"] != "yes" { continue }
            let title = t["title"].flatMap { $0.isEmpty ? nil : $0 }
            let lang = t["lang"].flatMap { $0.isEmpty ? nil : $0 }
            let codec = t["codec"] ?? ""
            let selected = t["selected"] == "yes"
            switch type {
            case "audio":
                let ch = Int(t["demux-channel-count"] ?? "") ?? 0
                let ff = Int(t["ff-index"] ?? "")
                let format = ff.flatMap { mediaInfoAudio[$0] } ?? Self.audioLabel(codec: codec, channels: ch, title: title)
                // "Japanese · Dolby TrueHD 7.1"; the track title (e.g. "Commentary", "Dub") goes underneath
                let langName = TrackNaming.displayName(lang: lang, title: nil)
                let label = [langName, format].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
                let isComm = (title ?? "").lowercased().contains("commentary")
                let detail = [isComm ? "Commentary" : nil, title.flatMap { isComm || format.contains($0) ? nil : $0 }]
                    .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
                audio.append(MediaTrack(id: id, kind: type, label: label, detail: detail, selected: selected, codec: codec,
                                        title: title, lang: lang))
            case "sub":
                let external = t["external"] == "yes"
                let forced = t["forced"] == "yes" || (title ?? "").lowercased().contains("forced")
                let sdh = TrackNaming.isSDH(title: title, flag: t["hearing-impaired"])
                // "Spanish (Latin America)", "English (Forced)"; format · source underneath
                let label = TrackNaming.displayName(lang: lang, title: title, forced: forced, sdh: sdh) ?? "Subtitles"
                let extra = external ? nil : TrackNaming.leftoverTitle(title, displayName: label)
                let detail = [extra, Self.subtitleCodecName(codec), external ? "Nimbus" : "built-in"]
                    .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
                subs.append(MediaTrack(id: id, kind: type, label: label, detail: detail, selected: selected, codec: codec,
                                       title: title, lang: lang, forced: forced, external: external, sdh: sdh))
            default:
                break
            }
        }
        if audio != audioTracks { audioTracks = audio }
        if subs != subtitleTracks { subtitleTracks = subs }
        tracksLoaded = true
        applyLanguagePrefs()
        // mpv may pick a track by itself (slang=en): give it the right styling override too.
        let selectedSub = subs.first(where: \.selected)
        if selectedSub?.id != lastStyledSubId, let t = selectedSub {
            applyTrackStyle(t)
        }
        lastStyledSubId = selectedSub?.id
    }

    @Published var tracksLoaded = false
    private var lastStyledSubId: Int?

    static func subtitleCodecName(_ codec: String) -> String? {
        switch codec.lowercased() {
        case "subrip", "srt": return "SRT"
        case "ass", "ssa": return "ASS"
        case "webvtt": return "WebVTT"
        case "mov_text": return "Text"
        case "hdmv_pgs_subtitle", "pgssub": return "PGS"
        case "dvd_subtitle", "dvdsub": return "VobSub"
        case "": return nil
        default: return codec.uppercased()
        }
    }

    /// Read on mpv's queue (a synchronous get on the main thread could wait on a busy mpv core and freeze the UI).
    private func updateHDRLabel() {
        guard hdrLabel == nil || hdrLabel?.isEmpty == true, let mpv else { return }
        let itemId = item.id
        mpv.readStrings(["video-params/primaries", "video-params/gamma", "video-params/h"]) { [weak self] v in
            guard let self, self.item.id == itemId else { return }
            func val(_ k: String) -> String { v[k].flatMap { $0 == "–" ? nil : $0 } ?? "" }
            self.applyHDRLabel(primaries: val("video-params/primaries"), gamma: val("video-params/gamma"),
                               h: Int(val("video-params/h")) ?? 0)
        }
    }

    private func applyHDRLabel(primaries: String, gamma: String, h: Int) {
        guard hdrLabel == nil || hdrLabel?.isEmpty == true else { return }
        let res = h >= 1600 ? "4K" : h >= 1000 ? "1080p" : h >= 700 ? "720p" : (h > 0 ? "\(h)p" : nil)
        if sourceResLabel == nil, !isConverting { sourceResLabel = res }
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

    // MARK: picture size (Fit / Zoom / Fill) and burned-in black bars

    /// Z key / button: Fit → Zoom → Fill → Fit, remembered per title.
    func cycleViewMode() { applyViewMode(viewMode.next(hasAutoCrop: encodedCrop != nil), announce: true); poke() }

    /// The view-mode menu lists these (Original framing only when bars were detected).
    var availableViewModes: [ViewMode] { encodedCrop != nil ? ViewMode.allCases : [.fit, .zoom, .fill] }

    func applyViewMode(_ requested: ViewMode, announce: Bool, remember: Bool = true) {
        // "Original framing" only exists once bars were found (a title saved as Original shows Fit until then;
        // applyDetectedCrop switches it back).
        let mode: ViewMode = requested == .original && encodedCrop == nil ? .fit : requested
        viewMode = mode
        mpv?.set("panscan", double: mode.panscan)
        if remember { Self.saveViewMode(mode, for: request.titleId) }
        applyCrop()
        if announce { showOSD(mode.announcement) }
        updateSubtitlePosition()
    }

    /// Display-only crop of burned-in bars (mpv video-crop) — off in "Original framing".
    private func applyCrop() {
        if let crop = encodedCrop, viewMode != .original {
            mpv?.set("video-crop", crop.mpvValue)
            // Crop sizes are in stored pixels; anamorphic video shows each pixel `pixelAspect` wide.
            videoAspect = Double(crop.w) * pixelAspect / Double(max(crop.h, 1))
        } else {
            mpv?.set("video-crop", "")
            if encodedCrop != nil { videoAspect = nil; refreshVideoAspect() }
        }
        if let t = styledTrack { applyTrackStyle(t) }    // video data on/off follows the crop (centring)
    }

    func showOSD(_ text: String) {
        osdText = text
        osdTimer?.invalidate()
        osdTimer = Timer.scheduledTimer(withTimeInterval: 1.6, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.osdText = nil }
        }
    }

    private static let viewModesKey = "playerViewModes"

    static func savedViewMode(for titleId: String) -> ViewMode {
        let all = UserDefaults.standard.dictionary(forKey: viewModesKey) as? [String: String] ?? [:]
        return all[titleId].flatMap(ViewMode.init(rawValue:)) ?? .fit
    }

    static func saveViewMode(_ mode: ViewMode, for titleId: String) {
        guard !titleId.isEmpty else { return }
        var all = UserDefaults.standard.dictionary(forKey: viewModesKey) as? [String: String] ?? [:]
        if mode == .fit { all.removeValue(forKey: titleId) } else { all[titleId] = mode.rawValue }
        UserDefaults.standard.set(all, forKey: viewModesKey)
    }

    /// Burned-in black bars (a 2.39:1 film encoded in a 16:9 frame): if every sample agrees, mpv crops them
    /// (`video-crop`, display-only) so Fit uses the whole screen width and subtitles sit in the bars area.
    /// Films with changing aspect (IMAX scenes) never get cropped.
    ///
    /// Cost control (this used to freeze/starve playback): a cached answer is applied immediately for any file;
    /// a fresh ffmpeg scan only runs for files on this Mac's own disk (never the Drive mount or HTTP), only after
    /// ~10 s of uninterrupted playback, at background priority, one at a time, and it's killed on close / next item.
    private func scheduleBarDetection() {
        barsTask?.cancel()
        guard let file = currentFile, file.isFileURL, let mpv else { barsStatus = "skipped (streamed)"; return }
        let itemId = item.id
        let isRemote = sourceKind != .localFile
        barsStatus = "checking cache"
        barsTask = Task { [weak self] in
            if let hit = await BarDetector.cached(path: file.path) {
                guard let self, !Task.isCancelled, self.item.id == itemId else { return }
                self.barsStatus = hit == nil ? "cached: none" : "cached: \(hit!.mpvValue)"
                if let crop = hit, self.cropAllowed(crop) { self.applyDetectedCrop(crop, announce: false) }
                return
            }
            if isRemote {
                // Drive file: never scanned during playback. The Nimbus server scans it in the background while
                // nothing is playing (server/bars.py) — use its answer if it has one, else it's queued for next time.
                guard let self else { return }
                guard let baseURL = self.baseURL,
                      let url = URL(string: "api/bars?video=\(HTTP.queryEscape(itemId))", relativeTo: baseURL) else {
                    self.barsStatus = "skipped (Drive, no server)"; return
                }
                let json = await HTTP.getJSON(url)
                guard !Task.isCancelled, !self.closed, self.item.id == itemId else { return }
                guard let json, json["known"] as? Bool == true else {
                    self.barsStatus = json == nil ? "Drive: server unreachable" : "Drive: queued on the server (next time)"
                    return
                }
                let crop = (json["crop"] as? String).flatMap(BarDetector.parseMPV)
                await BarDetector.store(path: file.path, crop: crop)
                guard !Task.isCancelled, !self.closed, self.item.id == itemId else { return }
                self.barsStatus = "Drive (server scan): \(crop?.mpvValue ?? "none")"
                if let crop, self.cropAllowed(crop) { self.applyDetectedCrop(crop, announce: false) }
                return
            }
            // Wait for ~10 s of smooth playback (playing, not buffering/seeking); any hiccup restarts the count.
            var stable = 0
            while stable < 10 {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                guard let self, !Task.isCancelled, !self.closed, self.item.id == itemId else { return }
                let smooth = !self.paused && !self.buffering && !self.atEnd && self.position > 0
                stable = smooth ? stable + 1 : 0
                self.barsStatus = "waiting for steady playback (\(stable)/10 s)"
            }
            guard let self, !Task.isCancelled else { return }
            let v: [String: String] = await withCheckedContinuation { cont in mpv.readStrings(["video-params/w", "video-params/h", "duration"]) { cont.resume(returning: $0) } }
            let w = Int(v["video-params/w"] ?? "") ?? 0
            let h = Int(v["video-params/h"] ?? "") ?? 0
            let dur = Double(v["duration"] ?? "") ?? self.duration
            guard !Task.isCancelled, self.item.id == itemId, w > 0, h > 0, dur > 120 else { self.barsStatus = "skipped (short/unknown)"; return }
            self.barsStatus = "scanning (background)"
            let started = Date()
            let crop = await BarDetector.cachedOrDetect(path: file.path, width: w, height: h, duration: dur, isRemote: false)
            guard !Task.isCancelled, !self.closed, self.item.id == itemId else { return }
            self.barsStatus = String(format: "scanned in %.0f s: %@", Date().timeIntervalSince(started), crop?.mpvValue ?? "none / gave up")
            if let crop, self.cropAllowed(crop) { self.applyDetectedCrop(crop, announce: true) }
        }
    }

    /// Pixel aspect (anamorphic DVDs etc.) and rotation of the current video, read when the file loads.
    private var pixelAspect: Double = 1
    private var videoRotation = 0
    private var videoSize: (w: Int, h: Int) = (0, 0)

    private func readVideoGeometry() {
        mpv?.readStrings(["video-params/par", "video-params/rotate", "video-params/w", "video-params/h"]) { [weak self] v in
            guard let self else { return }
            if let par = Double(v["video-params/par"] ?? ""), par > 0.2, par < 5 { self.pixelAspect = par }
            self.videoRotation = Int(v["video-params/rotate"] ?? "") ?? 0
            self.videoSize = (Int(v["video-params/w"] ?? "") ?? 0, Int(v["video-params/h"] ?? "") ?? 0)
            if let c = self.encodedCrop {
                if self.cropAllowed(c) { self.applyCrop() } else {
                    self.encodedCrop = nil
                    self.applyCrop()
                    self.videoAspect = nil; self.refreshVideoAspect()
                    if self.viewMode == .original { self.applyViewMode(.fit, announce: false, remember: false) }
                }
                self.updateSubtitlePosition()
            }
        }
    }

    /// A cached / scanned crop must fit this file as mpv decodes it (a re-encoded or re-muxed file at the same
    /// path and size is rare, but a crop outside the frame makes mpv show garbage), and rotated video is never
    /// cropped (the coordinates would be sideways).
    private func cropAllowed(_ c: BarDetector.Crop) -> Bool {
        if videoRotation % 180 != 0 { barsStatus += " (rotated: not cropped)"; return false }
        let (w, h) = videoSize
        if w > 0, h > 0, c.x + c.w > w || c.y + c.h > h { barsStatus += " (doesn't fit \(w)×\(h))"; return false }
        return true
    }

    private func applyDetectedCrop(_ crop: BarDetector.Crop, announce: Bool) {
        encodedCrop = crop
        if Self.savedViewMode(for: request.titleId) == .original, viewMode != .original {
            applyViewMode(.original, announce: false, remember: false)
            return
        }
        applyCrop()
        updateSubtitlePosition()
        if announce, viewMode != .original { showOSD("Black bars hidden — Z to change") }
    }

    /// While a video plays, the server's background bar scans (Drive files) wait — they'd compete for the network.
    private func pingBarsScanner() {
        guard !closed, !paused, let baseURL, let url = URL(string: "api/bars/playing", relativeTo: baseURL) else { return }
        var req = URLRequest(url: url.absoluteURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        RemoteAuth.authorize(&req)
        HTTP.session.dataTask(with: req).resume()
    }

    // MARK: progress (→ Nimbus web page → server, exactly like the web player)

    // MARK: adaptive variants

    /// Settings value → quality ("max" = Highest available = the file itself).
    static func quality(fromSetting s: String) -> StreamQuality? {
        switch s {
        case "auto": return .auto
        case "max", "highest", "original": return .original
        case "1080p": return .p1080
        case "720p": return .p720
        case "480p": return .p480
        case "saver", "datasaver": return .saver
        default: return nil
        }
    }

    /// Name of this device's default (for the Quality menu's footer).
    var deviceQualityName: String {
        switch request.deviceQuality ?? "auto" {
        case "max", "highest": return "Highest available"
        case "1080p", "720p", "480p": return request.deviceQuality ?? "Auto"
        case "saver", "datasaver": return "Data saver"
        default: return "Auto"
        }
    }

    /// Text on the Quality badges: "Auto · 720p", "1080p", "4K".
    var qualityBadge: String {
        let res = sourceResLabel ?? "Original"
        let live = isConverting ? (streamQuality == .auto ? autoStep : streamQuality).label : res
        if switching { return "Switching to \((streamQuality == .auto ? autoStep : streamQuality).label)…" }
        return (streamQuality == .auto ? "Auto · \(live)" : live) + upscaler.badgeSuffix
    }

    /// The mpv track of a variant: by its exact bandwidth, else by rank (both lists highest first), else master order.
    private func ladderTrack(_ r: StreamRendition) -> (id: Int, bw: Int)? {
        guard !ladderVideo.isEmpty else { return nil }
        let known = ladderVideo.contains { $0.bw > 0 }
        if known, let bw = r.bandwidth {
            return ladderVideo.min { abs($0.bw - bw) < abs($1.bw - bw) }
        }
        if known {
            let rs = ladder.sorted { $0.kbps > $1.kbps }, vs = ladderVideo.sorted { $0.bw > $1.bw }
            if rs.count == vs.count, let i = rs.firstIndex(of: r) { return vs[i] }
        }
        if let i = r.index {
            let vs = ladderVideo.sorted { $0.id < $1.id }
            if vs.indices.contains(i) { return vs[i] }
        }
        return nil
    }

    /// Switches to another variant of the adaptive session that's playing. false = not possible (needs a new load).
    @discardableResult
    private func ladderSelect(_ q: StreamQuality) -> Bool {
        guard isConverting, !ladder.isEmpty, !closed,
              let r = ladder.first(where: { $0.id == q.rawValue }) else { return false }
        guard let v = ladderTrack(r) else {
            if ladderVideo.isEmpty { ladderWant = q; return true }     // tracks not listed yet: applied when they are
            return false
        }
        mpv?.selectTrack("vid", id: v.id)
        if let a = ladderAudio.first(where: { $0.bw == v.bw && v.bw > 0 }) { mpv?.selectTrack("aid", id: a.id) }
        refreshTracks()
        return true
    }

    /// Settings → Playback (the page's Quality card), from the Quality menu.
    func openQualitySettings() {
        showQualityMenu = false
        bridge?.evaluate("location.hash = '#/settings/playback/quality'")
        close()
    }

    // MARK: versions (the same film on linked devices)

    var versions: [VersionOption] { request.versions }

    /// Plays another copy of this film from the same position. The page owns the library, so it is asked to
    /// switch: it saves the position (shared between copies) and sends a fresh play request for the other copy.
    func switchVersion(_ v: VersionOption) {
        guard !v.selected else { return }
        reportProgress("pause")
        guard let data = try? JSONSerialization.data(withJSONObject: [request.titleId, v.path]),
              let args = String(data: data, encoding: .utf8) else { return }
        bridge?.evaluate("window.NimbusLinked && NimbusLinked.playVersion && NimbusLinked.playVersion.apply(null, \(args))")
    }

    func reportProgress(_ event: String, forcePosition: Double? = nil) {
        guard duration > 0 else { return }
        let pos = forcePosition ?? position
        guard pos > 1 || event == "ended" else { return }
        sessionProgress[item.id] = EpisodeProgress(position: pos, duration: duration, finished: event == "ended")
        bridge?.sendProgress(item: item, titleId: request.titleId, position: pos, duration: duration, event: event)
    }

    // MARK: closing

    /// Display + system stay awake only while the video is really playing (not paused, not at the end, not closed).
    private func updateSleepGuard() {
        PlaybackSleepGuard.shared.set(.native, playing: !closed && !paused && !atEnd)
    }

    func close() {
        guard !closed else { return }
        closed = true
        airplay.reset(); airplayTick?.invalidate()
        PlaybackSleepGuard.shared.set(.native, playing: false)
        reportProgress("closed")
        progressTimer?.invalidate()
        hideTimer?.invalidate()
        subMarginTimer?.invalidate(); debugTimer?.invalidate()
        osdTimer?.invalidate(); styleOverrideTimer?.invalidate()
        watchdog?.cancel()
        markerTask?.cancel()
        loadTask?.cancel()
        switchTask?.cancel()
        barsTask?.cancel()
        BarDetector.cancelAll()
        upscaler.detach()
        mpv?.shutdown()
        mpv = nil
        if bridge?.partyWatch == true { bridge?.sendPartyState(["closed": true]) }
        bridge?.sendClosed(titleId: request.titleId, lastItem: item)
        let cb = onClose
        onClose = nil
        cb?()
    }
}
