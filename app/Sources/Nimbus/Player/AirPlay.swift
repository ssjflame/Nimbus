import SwiftUI
import AppKit
import AVFoundation
import AVKit

/// AirPlay from the Mac player. mpv can't AirPlay, so the AirPlay button carries an AVPlayer of its own, loaded with
/// the address the server hands out for TVs (POST /api/cast/start: the file when the TV plays it as it is, otherwise
/// a converted stream). When an Apple TV is picked, AVFoundation plays that on the TV, the picture here pauses and
/// the controls drive the TV; when AirPlay ends, the player here carries on from where the TV was.
@MainActor
final class AirPlayController: NSObject, ObservableObject, AVRoutePickerViewDelegate {
    let player = AVPlayer()
    /// the TV's name while AirPlaying (the player here shows "Playing on …")
    @Published private(set) var activeName: String?
    private var ticket: String?
    private var preparedFor: String?
    private var observer: NSKeyValueObservation?
    weak var model: PlayerModel?

    var active: Bool { activeName != nil }

    override init() {
        super.init()
        player.allowsExternalPlayback = true
        observer = player.observe(\.isExternalPlaybackActive, options: [.new]) { [weak self] p, _ in
            let on = p.isExternalPlaybackActive
            Task { @MainActor in self?.externalChanged(on) }
        }
    }

    /// The picker is about to open: get the TV's address ready so it can start as soon as one is picked.
    func routePickerViewWillBeginPresentingRoutes(_ routePickerView: AVRoutePickerView) {
        prepare()
    }

    func prepare() {
        guard let model, let base = model.baseURL else { return }
        let id = model.item.id
        if preparedFor == id { return }
        preparedFor = id
        Task { [weak self] in
            guard let url = URL(string: "api/cast/start?v=\(HTTP.queryEscape(id))", relativeTo: base) else { return }
            let j = await HTTP.postJSON(url, body: [:])
            guard let self, self.preparedFor == id else { return }
            guard let j, let u = (j["url"] as? String).flatMap(URL.init(string:)) else {
                self.preparedFor = nil
                model.showNotice((j?["error"] as? String) ?? "AirPlay needs Nimbus to be reachable on your home network.")
                return
            }
            self.stopTicket()
            self.ticket = j["ticket"] as? String
            self.player.replaceCurrentItem(with: AVPlayerItem(url: u))
            self.player.pause()
        }
    }

    private func externalChanged(_ on: Bool) {
        guard let model else { return }
        if on {
            let at = model.position
            model.pauseForCast()
            player.seek(to: CMTime(seconds: at, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
            player.play()
            activeName = "Apple TV"
        } else if activeName != nil {
            let at = player.currentTime().seconds
            player.pause()
            activeName = nil
            model.resumeAfterCast(at: at.isFinite ? at : model.position)
        }
    }


    // remote control while AirPlaying
    func toggle() { player.timeControlStatus == .playing ? player.pause() : player.play() }
    func seek(to t: Double) { player.seek(to: CMTime(seconds: max(0, t), preferredTimescale: 600)) }
    var position: Double { let s = player.currentTime().seconds; return s.isFinite ? s : 0 }
    var playing: Bool { player.timeControlStatus != .paused }

    /// The video changed (next episode) or the player closed.
    func reset() {
        if active { player.pause() }
        player.replaceCurrentItem(with: nil)
        activeName = nil
        preparedFor = nil
        stopTicket()
    }

    private func stopTicket() {
        guard let t = ticket, let base = model?.baseURL, let url = URL(string: "api/cast/stop", relativeTo: base) else { return }
        ticket = nil
        Task { _ = await HTTP.postJSON(url, body: ["ticket": t]) }
    }
}

/// The AirPlay button (AVRoutePickerView) for the player's control bar.
struct AirPlayButton: NSViewRepresentable {
    let controller: AirPlayController

    func makeNSView(context: Context) -> AVRoutePickerView {
        let v = AVRoutePickerView()
        v.player = controller.player
        v.delegate = controller
        v.isRoutePickerButtonBordered = false
        v.setRoutePickerButtonColor(.white, for: .normal)
        v.setRoutePickerButtonColor(NSColor(Theme.accent), for: .active)
        return v
    }

    func updateNSView(_ v: AVRoutePickerView, context: Context) {
        v.player = controller.player
    }
}
