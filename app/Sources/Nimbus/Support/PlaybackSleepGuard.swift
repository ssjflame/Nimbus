import Foundation

/// Keeps the display AND the system awake while a film/episode is actually playing (native player or the web
/// player), and lets the Mac sleep normally again on pause, end of file or close. Trailers never count.
@MainActor
final class PlaybackSleepGuard {
    static let shared = PlaybackSleepGuard()

    enum Source: Hashable { case native, web }

    private var playing: Set<Source> = []
    private var activity: NSObjectProtocol?

    func set(_ source: Source, playing isPlaying: Bool) {
        if isPlaying { playing.insert(source) } else { playing.remove(source) }
        update()
    }

    func releaseAll() {
        playing.removeAll()
        update()
    }

    private func update() {
        if !playing.isEmpty, activity == nil {
            activity = ProcessInfo.processInfo.beginActivity(
                options: [.idleDisplaySleepDisabled, .idleSystemSleepDisabled, .userInitiated],
                reason: "Playing video")
        } else if playing.isEmpty, let a = activity {
            ProcessInfo.processInfo.endActivity(a)
            activity = nil
        }
    }
}
