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

    init(layer: CAMetalLayer, spatialAudio: Bool) throws {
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
            ("interpolation", "no"),
            ("keep-open", "yes"),                    // stay on the last frame so we can show "Next episode"
            ("idle", "yes"),
            ("input-default-bindings", "no"),
            ("input-vo-keyboard", "no"),
            ("osc", "no"),
            ("osd-level", "0"),
            ("ytdl", "no"),
            ("sub-auto", "no"),
            ("sub-font-size", "46"),
            ("sub-border-size", "2.6"),
            ("sub-shadow-offset", "1.5"),
            ("sub-margin-y", "46"),
            ("cache", "yes"),
            ("demuxer-max-bytes", "1GiB"),
            ("demuxer-max-back-bytes", "256MiB"),
            ("demuxer-readahead-secs", "90"),
            ("network-timeout", "30"),
            ("audio-exclusive", "no"),
            ("audio-spdif", ""),                     // decode everything to PCM (no bitstream passthrough)
            ("volume-max", "100"),
            ("alang", "en,eng"),
            ("slang", "en,eng"),
            ("screenshot-directory", "~/Pictures"),
        ] + MPVController.audioOptions(spatial: spatialAudio)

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
        observe("volume", MPV_FORMAT_DOUBLE)
        observe("mute", MPV_FORMAT_FLAG)
        observe("sub-delay", MPV_FORMAT_DOUBLE)
        observe("track-list", MPV_FORMAT_NONE)
        observe("aid", MPV_FORMAT_NONE)
        observe("sid", MPV_FORMAT_NONE)
        observe("video-params/primaries", MPV_FORMAT_NONE)

        mpv_set_wakeup_callback(h, { ctx in
            guard let ctx else { return }
            let me = Unmanaged<MPVController>.fromOpaque(ctx).takeUnretainedValue()
            me.queue.async { me.drainEvents() }
        }, Unmanaged.passUnretained(self).toOpaque())
    }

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

    func command(_ args: [String]) {
        guard isAlive else { return }
        var cArgs: [UnsafeMutablePointer<CChar>?] = args.map { strdup($0) }
        cArgs.append(nil)
        defer { cArgs.forEach { free($0) } }
        cArgs.withUnsafeMutableBufferPointer { buffer in
            buffer.baseAddress!.withMemoryRebound(to: UnsafePointer<CChar>?.self, capacity: buffer.count) { ptr in
                _ = mpv_command(handle, ptr)
            }
        }
    }

    func set(_ name: String, _ value: String) {
        guard isAlive else { return }
        mpv_set_property_string(handle, name, value)
    }

    func set(_ name: String, double value: Double) {
        guard isAlive else { return }
        var v = value
        mpv_set_property(handle, name, MPV_FORMAT_DOUBLE, &v)
    }

    func set(_ name: String, flag value: Bool) {
        guard isAlive else { return }
        var v: Int32 = value ? 1 : 0
        mpv_set_property(handle, name, MPV_FORMAT_FLAG, &v)
    }

    func getString(_ name: String) -> String? {
        guard isAlive, let c = mpv_get_property_string(handle, name) else { return nil }
        defer { mpv_free(c) }
        return String(cString: c)
    }

    func getDouble(_ name: String) -> Double? {
        guard isAlive else { return nil }
        var v: Double = 0
        return mpv_get_property(handle, name, MPV_FORMAT_DOUBLE, &v) >= 0 ? v : nil
    }

    /// Start position is set through the `start` option (works with every mpv version; the per-file
    /// options argument of `loadfile` moved in mpv 0.38).
    func load(_ url: URL, start: Double) {
        set("start", start > 1 ? String(format: "%.3f", start) : "none")
        command(["loadfile", url.absoluteString, "replace"])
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
        mpv_set_wakeup_callback(h, nil, nil)
        queue.async {
            mpv_terminate_destroy(h)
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
            case MPV_EVENT_SHUTDOWN:
                DispatchQueue.main.async { [weak self] in self?.onEvent?(.shutdown) }
                return
            default:
                break
            }
        }
    }
}
