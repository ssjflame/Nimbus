// Thin wrapper around libmpv for the native Mac player. PlayerModel owns one and drives it; mpv draws into a
// CAMetalLayer.

import Foundation
import QuartzCore

#if canImport(Libmpv)
import Libmpv          // MPVKit
#elseif canImport(MPVKit)
import MPVKit
#elseif canImport(Cmpv)
import Cmpv            // Homebrew fallback (project-homebrew.yml)
#endif

/// A thin, thread-safe wrapper around libmpv. mpv renders straight into a CAMetalLayer (vo=gpu-next via MoltenVK),
/// decodes everything itself (HEVC/AV1 with VideoToolbox, TrueHD / DTS-HD MA / E-AC-3 losslessly in FFmpeg).
final class MPVController: @unchecked Sendable {
    enum Event {
        case fileLoaded
        case endFile(eof: Bool, error: String?)
        case tracksChanged
        /// Playback (re)started after a load or seek: the first frame of a new file is on screen.
        case playbackRestart
        case shutdown
    }

    /// Main-thread callbacks.
    var onProperty: ((String, Any?) -> Void)?
    var onEvent: ((Event) -> Void)?

    private let handle: OpaquePointer
    private let queue = DispatchQueue(label: "nimbus.mpv.events", qos: .userInitiated)
    private let lock = NSLock()
    private var alive = true

    private var isAlive: Bool { lock.lock(); defer { lock.unlock() }; return alive }

    struct InitError: Error, LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    init(layer: CAMetalLayer, spatialAudio: Bool, subtitleOptions: [(String, String)] = []) throws {
        guard let h = mpv_create() else { throw InitError(message: "libmpv couldn't be created") }
        handle = h

        // Render into our Metal layer.
        var wid = Int64(Int(bitPattern: Unmanaged.passUnretained(layer).toOpaque()))
        mpv_set_option(h, "wid", MPV_FORMAT_INT64, &wid)

        let options: [(String, String)] = [
            ("vo", "gpu-next"),
            ("gpu-api", "vulkan"),
            ("gpu-context", "moltenvk"),
            ("hwdec", "videotoolbox"),               // HEVC 10-bit / AV1 (M3+) / H.264 on the media engine
            ("target-colorspace-hint", "yes"),       // HDR10 / HLG / Dolby Vision → macOS EDR on the XDR display
            ("hdr-compute-peak", "auto"),
            ("video-sync", "display-resample"),
            // Fit = perfectly centred: no alignment offset and no reserved margins (the SwiftUI controls overlay the
            // picture, they never shrink it). Equal bars top and bottom for a 2.39:1 film in a 16:10 window.
            ("video-align-x", "0"),
            ("video-align-y", "0"),
            ("video-margin-ratio-left", "0"),
            ("video-margin-ratio-right", "0"),
            ("video-margin-ratio-top", "0"),
            ("video-margin-ratio-bottom", "0"),
            ("interpolation", "no"),
            ("keep-open", "yes"),                    // stay on the last frame so we can show "Next episode"
            ("idle", "yes"),
            ("input-default-bindings", "no"),
            ("input-vo-keyboard", "no"),
            ("osc", "no"),
            ("osd-level", "0"),
            ("ytdl", "no"),
            ("sub-auto", "no"),
            // Big 4K files + fast skipping: keep a large forward cache and a generous backward cache so
            // seeking back is instant, and never wait for a full cache before (re)starting playback.
            ("cache", "yes"),
            ("demuxer-max-bytes", "1500MiB"),
            ("demuxer-max-back-bytes", "500MiB"),
            ("demuxer-readahead-secs", "60"),
            ("demuxer-seekable-cache", "yes"),
            ("cache-pause-initial", "no"),
            ("cache-pause-wait", "0.6"),
            ("hr-seek", "yes"),
            ("hr-seek-framedrop", "yes"),
            ("vd-lavc-threads", "0"),
            ("network-timeout", "30"),
            ("audio-exclusive", "no"),
            ("audio-spdif", ""),                     // decode everything to PCM (no bitstream passthrough)
            ("volume-max", "100"),
            ("alang", "en,eng"),
            ("slang", "en,eng"),
            ("screenshot-directory", "~/Pictures"),
        ] + MPVController.audioOptions(spatial: spatialAudio) + subtitleOptions

        for (k, v) in options {
            mpv_set_option_string(h, k, v)
        }
        mpv_request_log_messages(h, "warn")

        let status = mpv_initialize(h)
        guard status >= 0 else {
            mpv_terminate_destroy(h)
            throw InitError(message: "libmpv failed to start: \(String(cString: mpv_error_string(status)))")
        }

        observe("time-pos", MPV_FORMAT_DOUBLE)
        observe("duration", MPV_FORMAT_DOUBLE)
        observe("pause", MPV_FORMAT_FLAG)
        observe("paused-for-cache", MPV_FORMAT_FLAG)
        observe("seeking", MPV_FORMAT_FLAG)
        observe("eof-reached", MPV_FORMAT_FLAG)
        observe("demuxer-cache-time", MPV_FORMAT_DOUBLE)
        observe("demuxer-cache-duration", MPV_FORMAT_DOUBLE)
        observe("cache-buffering-state", MPV_FORMAT_INT64)
        observe("cache-speed", MPV_FORMAT_INT64)
        observe("volume", MPV_FORMAT_DOUBLE)
        observe("mute", MPV_FORMAT_FLAG)
        observe("sub-delay", MPV_FORMAT_DOUBLE)
        observe("track-list", MPV_FORMAT_NONE)
        observe("aid", MPV_FORMAT_NONE)
        observe("sid", MPV_FORMAT_NONE)
        observe("video-params/primaries", MPV_FORMAT_NONE)

        // The callback holds a +1 reference that `shutdown` releases only after mpv is destroyed, so a wakeup that
        // races the teardown can never touch a freed controller.
        let retained = Unmanaged.passRetained(self)
        callbackRef = retained
        mpv_set_wakeup_callback(h, { ctx in
            guard let ctx else { return }
            let me = Unmanaged<MPVController>.fromOpaque(ctx).takeUnretainedValue()
            me.queue.async { me.drainEvents() }
        }, retained.toOpaque())
    }

    private var callbackRef: Unmanaged<MPVController>?

    /// Spatial Audio: mpv's AVFoundation output (AVSampleBufferAudioRenderer) gets the full multichannel PCM and
    /// macOS virtualises it on MacBook speakers / AirPods. Off: CoreAudio, mixed to whatever the device has.
    static func audioOptions(spatial: Bool) -> [(String, String)] {
        spatial
            ? [("ao", "avfoundation,coreaudio"), ("audio-channels", "7.1,5.1,stereo")]
            : [("ao", "coreaudio"), ("audio-channels", "auto")]
    }

    private func observe(_ name: String, _ format: mpv_format) {
        mpv_observe_property(handle, 0, name, format)
    }

    // MARK: commands / properties (any thread)

    // Everything callable from the main thread is ASYNC: mpv copies the arguments immediately and runs them on its
    // core thread, so the UI can never freeze waiting for mpv (it used to, while a file on the Drive mount was still
    // opening and the core was busy). Results/errors aren't needed by the callers.
    func command(_ args: [String]) {
        guard isAlive else { return }
        var cArgs: [UnsafeMutablePointer<CChar>?] = args.map { strdup($0) }
        cArgs.append(nil)
        defer { cArgs.forEach { free($0) } }
        cArgs.withUnsafeMutableBufferPointer { buffer in
            buffer.baseAddress!.withMemoryRebound(to: UnsafePointer<CChar>?.self, capacity: buffer.count) { ptr in
                _ = mpv_command_async(handle, 0, ptr)
            }
        }
    }

    func set(_ name: String, _ value: String) {
        setAsync(name, value)
    }

    func set(_ name: String, double value: Double) {
        guard isAlive else { return }
        var v = value
        _ = mpv_set_property_async(handle, 0, name, MPV_FORMAT_DOUBLE, &v)
    }

    func set(_ name: String, flag value: Bool) {
        guard isAlive else { return }
        var v: Int32 = value ? 1 : 0
        _ = mpv_set_property_async(handle, 0, name, MPV_FORMAT_FLAG, &v)
    }

    /// Synchronous getters: only call these on `queue` (readTracks / readStrings), never from the main thread.
    private func getString(_ name: String) -> String? {
        guard isAlive, let c = mpv_get_property_string(handle, name) else { return nil }
        defer { mpv_free(c) }
        return String(cString: c)
    }

    private func getDouble(_ name: String) -> Double? {
        guard isAlive else { return nil }
        var v: Double = 0
        return mpv_get_property(handle, name, MPV_FORMAT_DOUBLE, &v) >= 0 ? v : nil
    }

    /// Sets a property without blocking the caller. Switching an embedded subtitle/audio track makes mpv do a
    /// "refresh seek" on the demuxer; for a file streamed over HTTP from the Nimbus server (or a Google Drive mount)
    /// that can take seconds, and a synchronous set/get from the main thread froze the whole player meanwhile.
    func setAsync(_ name: String, _ value: String) {
        guard isAlive else { return }
        var cValue: UnsafeMutablePointer<CChar>? = strdup(value)
        defer { free(cValue) }
        _ = mpv_set_property_async(handle, 0, name, MPV_FORMAT_STRING, &cValue)
    }

    /// Selects a track by its mpv id (`track-list/N/id`, never the array index or ff-index); nil = off.
    func selectTrack(_ property: String, id: Int?) {
        guard isAlive else { return }
        if let id {
            var v = Int64(id)
            _ = mpv_set_property_async(handle, 0, property, MPV_FORMAT_INT64, &v)
        } else {
            setAsync(property, "no")
        }
    }

    /// One snapshot of the track list, read on mpv's own serial queue (so it can't race `shutdown`'s
    /// terminate/destroy and never blocks the main thread). Each entry has string values for: type, id, title,
    /// lang, codec, selected, external, ff-index, demux-channel-count, forced.
    func readTracks(_ completion: @escaping ([[String: String]]) -> Void) {
        queue.async { [weak self] in
            guard let self, self.isAlive else { return }
            let keys = ["type", "id", "title", "lang", "codec", "selected", "external", "ff-index", "demux-channel-count", "forced", "hearing-impaired", "external-filename", "hls-bitrate"]
            let count = Int(self.getString("track-list/count") ?? "0") ?? 0
            var out: [[String: String]] = []
            for i in 0..<min(count, 256) {
                var t: [String: String] = [:]
                for k in keys { if let v = self.getString("track-list/\(i)/\(k)") { t[k] = v } }
                out.append(t)
            }
            DispatchQueue.main.async { completion(out) }
        }
    }

    /// Several properties at once for the debug HUD, read off the main thread.
    func readStrings(_ names: [String], _ completion: @escaping ([String: String]) -> Void) {
        queue.async { [weak self] in
            guard let self, self.isAlive else { return }
            var out: [String: String] = [:]
            for n in names { out[n] = self.getString(n) ?? "–" }
            DispatchQueue.main.async { completion(out) }
        }
    }

    /// Where the bytes come from — decides how far ahead mpv reads and how big its stream buffer is.
    enum SourceKind: String {
        case localFile      // on this Mac's own disk: fast, small read-ahead is plenty
        case driveFile      // on the rclone Google Drive mount: slow first bytes, read far ahead in big chunks
        case http           // streamed from the Nimbus server (remote, or the file isn't reachable as a path)

        var readAheadSecs: String { self == .localFile ? "60" : "120" }
        var streamBufferSize: String { self == .driveFile ? "4MiB" : "512KiB" }
    }

    /// Start position is set through the `start` option (works with every mpv version; the per-file
    /// options argument of `loadfile` moved in mpv 0.38). Local files are opened by path, so mpv reads them
    /// directly instead of going through the Nimbus server's HTTP streaming.
    func load(_ url: URL, start: Double, source: SourceKind) {
        // An https server this Mac is connected to is played through the app's loopback proxy, which checks the
        // pinned certificate and adds the token itself — mpv never sees either (see MediaProxy).
        let url = MediaProxy.shared.playable(url)
        set("demuxer-readahead-secs", source.readAheadSecs)
        set("stream-buffer-size", source.streamBufferSize)
        set("start", start > 1 ? String(format: "%.3f", start) : "none")
        // Streaming from the server this Mac is connected to: send this device's token (also used for HLS
        // segments and subtitle files mpv fetches). Never sent to any other host.
        if !url.isFileURL, let token = RemoteAuth.token(for: url) {
            set("http-header-fields", "Authorization: Bearer " + token)
        } else {
            set("http-header-fields", "")
        }
        command(["loadfile", url.isFileURL ? url.path : url.absoluteString, "replace"])
    }

    /// Fast, approximate seek to the nearest keyframe — used while dragging the scrubber.
    func seekKeyframe(to seconds: Double) {
        command(["seek", String(format: "%.2f", max(0, seconds)), "absolute+keyframes"])
    }

    func applyAudio(spatial: Bool) {
        for (k, v) in MPVController.audioOptions(spatial: spatial) { set(k, v) }
        command(["ao-reload"])
    }

    /// Stops playback and destroys mpv off the main thread (terminate can block briefly).
    func shutdown() {
        lock.lock()
        guard alive else { lock.unlock(); return }
        alive = false
        lock.unlock()
        let h = handle
        let ref = callbackRef
        callbackRef = nil
        mpv_set_wakeup_callback(h, nil, nil)
        queue.async {
            mpv_terminate_destroy(h)
            ref?.release()
        }
    }

    // MARK: events (on `queue`)

    private func drainEvents() {
        while isAlive {
            guard let event = mpv_wait_event(handle, 0) else { break }
            let id = event.pointee.event_id
            if id == MPV_EVENT_NONE { break }
            switch id {
            case MPV_EVENT_PROPERTY_CHANGE:
                guard let data = event.pointee.data else { continue }
                let prop = data.assumingMemoryBound(to: mpv_event_property.self).pointee
                let name = String(cString: prop.name)
                var value: Any?
                if let p = prop.data {
                    switch prop.format {
                    case MPV_FORMAT_DOUBLE: value = p.assumingMemoryBound(to: Double.self).pointee
                    case MPV_FORMAT_FLAG: value = p.assumingMemoryBound(to: Int32.self).pointee != 0
                    case MPV_FORMAT_INT64: value = p.assumingMemoryBound(to: Int64.self).pointee
                    default: value = nil
                    }
                }
                let isTracks = name == "track-list" || name == "aid" || name == "sid"
                DispatchQueue.main.async { [weak self] in
                    self?.onProperty?(name, value)
                    if isTracks { self?.onEvent?(.tracksChanged) }
                }
            case MPV_EVENT_FILE_LOADED:
                DispatchQueue.main.async { [weak self] in self?.onEvent?(.fileLoaded) }
            case MPV_EVENT_END_FILE:
                var eof = false
                var err: String?
                if let data = event.pointee.data {
                    let end = data.assumingMemoryBound(to: mpv_event_end_file.self).pointee
                    eof = end.reason == MPV_END_FILE_REASON_EOF
                    if end.reason == MPV_END_FILE_REASON_ERROR {
                        err = String(cString: mpv_error_string(end.error))
                    }
                }
                DispatchQueue.main.async { [weak self] in self?.onEvent?(.endFile(eof: eof, error: err)) }
            case MPV_EVENT_LOG_MESSAGE:
                if let data = event.pointee.data {
                    let msg = data.assumingMemoryBound(to: mpv_event_log_message.self).pointee
                    NSLog("mpv [%@] %@", String(cString: msg.prefix), String(cString: msg.text).trimmingCharacters(in: .newlines))
                }
            case MPV_EVENT_PLAYBACK_RESTART:
                DispatchQueue.main.async { [weak self] in self?.onEvent?(.playbackRestart) }
            case MPV_EVENT_SHUTDOWN:
                DispatchQueue.main.async { [weak self] in self?.onEvent?(.shutdown) }
                return
            default:
                break
            }
        }
    }
}
