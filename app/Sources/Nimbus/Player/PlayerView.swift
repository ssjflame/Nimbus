import SwiftUI
import AppKit

/// Netflix-style controls over the mpv video, in Nimbus's colours.
struct PlayerView: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        ZStack {
            Color.black
            MPVVideoView(model: model)
                .contentShape(Rectangle())
                .onTapGesture(count: 2) { model.toggleFullScreen() }
                .onTapGesture { model.togglePause() }

            if model.buffering && model.errorText == nil {
                VStack(spacing: 10) {
                    ProgressView()
                        .controlSize(.large)
                        .tint(.white)
                    if let pct = model.cachePercent {
                        Text("Buffering \(pct)%")
                            .font(.system(size: 13, weight: .semibold).monospacedDigit())
                            .foregroundStyle(.white.opacity(0.85))
                    }
                }
                .allowsHitTesting(false)
            }

            if let error = model.errorText {
                ErrorOverlay(message: error) { model.close() }
            }

            VStack(spacing: 0) {
                TopBar(model: model)
                Spacer()
                BottomArea(model: model)
            }
            .opacity(model.controlsVisible ? 1 : 0)
            .allowsHitTesting(model.controlsVisible)

            // Skip Intro / Next Episode stay visible (and clickable) even when the controls are hidden.
            VStack {
                Spacer()
                HStack {
                    Spacer()
                    if let label = model.skipLabel {
                        SkipButton(label: label) { model.skip() }
                            .transition(.opacity)
                    } else if let left = model.nextCountdown, let next = model.nextItem {
                        NextEpisodeCard(next: next, secondsLeft: left,
                                        play: { model.playNext() },
                                        watchCredits: { model.watchCredits() })
                            .transition(.opacity.combined(with: .move(edge: .trailing)))
                    }
                }
                .padding(.trailing, 40)
                .padding(.bottom, model.controlsVisible ? 130 : 48)
            }
            .animation(.easeOut(duration: 0.25), value: model.skipLabel)
            .animation(.easeOut(duration: 0.25), value: model.nextCountdown == nil)
        }
        .overlay(alignment: .topLeading) {
            if model.showDebugHUD {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Subtitle debug (⌥⌘D)").font(.system(size: 11, weight: .bold))
                    ForEach(model.debugLines, id: \.self) { Text($0) }
                }
                .font(.system(size: 10.5, design: .monospaced))
                .foregroundStyle(.white)
                .padding(10)
                .background(Color.black.opacity(0.75), in: RoundedRectangle(cornerRadius: 8))
                .padding(.top, 110).padding(.leading, 28)
                .allowsHitTesting(false)
                .textSelection(.disabled)
            }
        }
        .onContinuousHover { phase in
            if case .active = phase { model.poke() }
        }
        .preferredColorScheme(.dark)
        .ignoresSafeArea()
    }
}

// MARK: top

private struct TopBar: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        HStack(alignment: .center, spacing: 18) {
            Button { model.close() } label: {
                Image(systemName: "arrow.left")
                    .font(.system(size: 22, weight: .semibold))
                    .frame(width: 44, height: 44)
            }
            .buttonStyle(IconButtonStyle())
            .help("Back to Nimbus")

            VStack(alignment: .leading, spacing: 2) {
                Text(model.item.title)
                    .font(.system(size: 18, weight: .bold))
                if !model.item.subtitle.isEmpty {
                    Text(model.item.subtitle)
                        .font(.system(size: 13))
                        .foregroundStyle(Theme.muted)
                }
            }
            Spacer()
            if let hdr = model.hdrLabel, !hdr.isEmpty {
                Text(hdr)
                    .font(.system(size: 11, weight: .bold))
                    .padding(.horizontal, 7).padding(.vertical, 3)
                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Color.white.opacity(0.5), lineWidth: 1))
                    .foregroundStyle(.white.opacity(0.85))
            }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 28)
        .padding(.top, 34)
        .padding(.bottom, 40)
        .background(LinearGradient(colors: [.black.opacity(0.75), .clear], startPoint: .top, endPoint: .bottom))
    }
}

// MARK: bottom

private struct BottomArea: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        VStack(spacing: 14) {
            HStack(spacing: 14) {
                Scrubber(position: model.position, duration: model.duration, cached: model.cachedUntil,
                         onScrub: { t in model.scrub(to: t) }) { t in
                    model.seek(to: t)
                }
                Text(formatTime(max(0, model.duration - model.position)))
                    .font(.system(size: 14, weight: .medium).monospacedDigit())
                    .foregroundStyle(.white)
                    .frame(minWidth: 56, alignment: .trailing)
            }
            HStack(spacing: 22) {
                Button { model.togglePause() } label: {
                    Image(systemName: model.paused ? "play.fill" : "pause.fill").font(.system(size: 26))
                }
                .buttonStyle(IconButtonStyle()).help(model.paused ? "Play (space)" : "Pause (space)")

                Button { model.seek(by: -10) } label: {
                    Image(systemName: "gobackward.10").font(.system(size: 24))
                }
                .buttonStyle(IconButtonStyle()).help("Back 10 seconds (←)")

                Button { model.seek(by: 10) } label: {
                    Image(systemName: "goforward.10").font(.system(size: 24))
                }
                .buttonStyle(IconButtonStyle()).help("Forward 10 seconds (→)")

                VolumeControl(model: model)

                Spacer()

                Text(model.item.subtitle.isEmpty ? model.item.title : "\(model.item.title)  ·  \(model.item.subtitle)")
                    .font(.system(size: 15, weight: .semibold))
                    .lineLimit(1)
                    .foregroundStyle(.white.opacity(0.9))

                Spacer()

                if model.hasNext {
                    Button { model.playNext() } label: {
                        Image(systemName: "forward.end.fill").font(.system(size: 22))
                    }
                    .buttonStyle(IconButtonStyle()).help("Next episode")
                }

                Button { model.showTrackMenu.toggle() } label: {
                    Image(systemName: "captions.bubble").font(.system(size: 22))
                }
                .buttonStyle(IconButtonStyle())
                .help("Audio & subtitles (S for subtitles on/off)")
                .popover(isPresented: $model.showTrackMenu, arrowEdge: .top) {
                    TrackMenu(model: model)
                }

                Button { model.toggleFullScreen() } label: {
                    Image(systemName: model.isFullScreen ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                        .font(.system(size: 21, weight: .semibold))
                }
                .buttonStyle(IconButtonStyle()).help("Full screen (F)")
            }
            .foregroundStyle(.white)
        }
        .padding(.horizontal, 28)
        .padding(.top, 60)
        .padding(.bottom, 26)
        .background(LinearGradient(colors: [.clear, .black.opacity(0.8)], startPoint: .top, endPoint: .bottom))
    }
}

/// Seek bar: sky-blue played part, grey buffered part, knob + time bubble while hovering/dragging.
private struct Scrubber: View {
    let position: Double
    let duration: Double
    let cached: Double
    var onScrub: ((Double) -> Void)? = nil
    let onSeek: (Double) -> Void

    @State private var dragFraction: Double?
    @State private var hoverFraction: Double?

    var body: some View {
        GeometryReader { geo in
            let w = max(geo.size.width, 1)
            let played = duration > 0 ? (dragFraction ?? position / duration) : 0
            let buffered = duration > 0 ? min(1, cached / duration) : 0
            let active = dragFraction != nil || hoverFraction != nil
            ZStack(alignment: .leading) {
                Capsule().fill(Color.white.opacity(0.25))
                Capsule().fill(Color.white.opacity(0.4)).frame(width: w * buffered)
                Capsule().fill(Theme.skyGradient).frame(width: w * min(max(played, 0), 1))
                Circle()
                    .fill(Theme.accent)
                    .frame(width: active ? 16 : 12, height: active ? 16 : 12)
                    .offset(x: w * min(max(played, 0), 1) - (active ? 8 : 6))
                if let f = dragFraction ?? hoverFraction, duration > 0 {
                    Text(formatTime(f * duration))
                        .font(.system(size: 12, weight: .semibold).monospacedDigit())
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(RoundedRectangle(cornerRadius: 4).fill(Color.black.opacity(0.8)))
                        .foregroundStyle(.white)
                        .offset(x: min(max(w * f - 24, 0), w - 48), y: -26)
                }
            }
            .frame(height: active ? 6 : 4)
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .onContinuousHover { phase in
                switch phase {
                case .active(let p): hoverFraction = min(max(p.x / w, 0), 1)
                case .ended: hoverFraction = nil
                }
            }
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { v in
                    let f = min(max(v.location.x / w, 0), 1)
                    dragFraction = f
                    // Only preview-seek on real drags, not on a plain click (that seeks exactly on release).
                    if abs(v.translation.width) > 3, duration > 0 { onScrub?(f * duration) }
                }
                .onEnded { v in
                    let f = min(max(v.location.x / w, 0), 1)
                    dragFraction = nil
                    onSeek(f * duration)
                })
            .animation(.easeOut(duration: 0.12), value: active)
        }
        .frame(height: 22)
    }
}

private struct VolumeControl: View {
    @ObservedObject var model: PlayerModel
    @State private var hovering = false

    var body: some View {
        HStack(spacing: 8) {
            Button { model.toggleMute() } label: {
                Image(systemName: icon).font(.system(size: 22)).frame(width: 30)
            }
            .buttonStyle(IconButtonStyle()).help("Mute (M)")
            if hovering {
                Slider(value: Binding(get: { model.muted ? 0 : model.volume }, set: { model.setVolume($0) }), in: 0...100)
                    .frame(width: 100)
                    .tint(Theme.accent)
                    .transition(.opacity)
            }
        }
        .onHover { h in withAnimation(.easeOut(duration: 0.15)) { hovering = h } }
    }

    private var icon: String {
        if model.muted || model.volume < 1 { return "speaker.slash.fill" }
        if model.volume < 34 { return "speaker.wave.1.fill" }
        if model.volume < 67 { return "speaker.wave.2.fill" }
        return "speaker.wave.3.fill"
    }
}

// MARK: audio & subtitles menu

private struct TrackMenu: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        HStack(alignment: .top, spacing: 36) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Audio").font(.system(size: 17, weight: .bold))
                if model.audioTracks.isEmpty {
                    Text("Loading…").foregroundStyle(Theme.muted)
                }
                ForEach(model.audioTracks) { t in
                    TrackRow(title: t.label, detail: t.detail, selected: t.selected) { model.selectAudio(t.id) }
                }
                Divider().overlay(Color.white.opacity(0.15)).padding(.vertical, 4)
                Toggle(isOn: Binding(get: { AppModel.shared.spatialAudio }, set: { AppModel.shared.spatialAudio = $0 })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Spatial Audio").font(.system(size: 13, weight: .semibold))
                        Text("Virtual surround on MacBook speakers & AirPods").font(.system(size: 11)).foregroundStyle(Theme.muted)
                    }
                }
                .toggleStyle(.switch)
                .tint(Theme.accent)
            }
            .frame(width: 270, alignment: .leading)

            VStack(alignment: .leading, spacing: 10) {
                Text("Subtitles").font(.system(size: 17, weight: .bold))
                // Always shown — Off plus every track, even before the file has finished loading.
                TrackRow(title: "Off", detail: "", selected: !model.subtitleTracks.contains(where: \.selected)) {
                    model.selectSubtitle(nil)
                }
                if !model.tracksLoaded {
                    Text("Loading…").foregroundStyle(Theme.muted)
                } else if model.subtitleTracks.isEmpty {
                    Text("No subtitles in this file. Download some from the Nimbus player's subtitle menu.")
                        .font(.system(size: 11)).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ForEach(model.subtitleTracks) { t in
                    TrackRow(title: t.label, detail: t.detail, selected: t.selected) { model.selectSubtitle(t.id) }
                }
                Divider().overlay(Color.white.opacity(0.15)).padding(.vertical, 4)
                Text("Style").font(.system(size: 13, weight: .semibold))
                Picker("Style", selection: Binding(get: { model.subtitleMode }, set: { model.setSubtitleMode($0) })) {
                    ForEach(SubtitleMode.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 200)
                Text(model.subtitleMode == .nimbus
                     ? "Your Nimbus subtitle style, also on built-in tracks"
                     : "Built-in tracks keep their own look and placement")
                    .font(.system(size: 11)).foregroundStyle(Theme.muted)
                if model.subtitleTracks.contains(where: \.selected) {
                    Text("Timing").font(.system(size: 13, weight: .semibold))
                        .padding(.top, 4)
                    HStack(spacing: 10) {
                        Button("−0.5s") { model.nudgeSubtitles(-0.5) }
                        Button("−0.1s") { model.nudgeSubtitles(-0.1) }
                        Text(String(format: "%+.1fs", model.subDelay))
                            .font(.system(size: 13, weight: .semibold).monospacedDigit())
                            .frame(minWidth: 52)
                        Button("+0.1s") { model.nudgeSubtitles(0.1) }
                        Button("+0.5s") { model.nudgeSubtitles(0.5) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    Button("Reset timing") { model.resetSubtitleDelay() }
                        .buttonStyle(.link)
                        .font(.system(size: 12))
                }
            }
            .frame(width: 270, alignment: .leading)
        }
        .padding(24)
        .foregroundStyle(.white)
        .background(Color(hex: 0x181818))
        .preferredColorScheme(.dark)
    }
}

private struct TrackRow: View {
    let title: String
    let detail: String
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Image(systemName: "checkmark")
                    .font(.system(size: 12, weight: .bold))
                    .opacity(selected ? 1 : 0)
                    .frame(width: 14)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).font(.system(size: 14, weight: selected ? .semibold : .regular))
                    if !detail.isEmpty {
                        Text(detail).font(.system(size: 11)).foregroundStyle(Theme.muted)
                    }
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
            .foregroundStyle(selected ? Color.white : Color.white.opacity(0.7))
        }
        .buttonStyle(.plain)
    }
}

// MARK: skip / next / error

private struct SkipButton: View {
    let label: String
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            Text(label)
                .font(.system(size: 16, weight: .semibold))
                .padding(.horizontal, 22).padding(.vertical, 11)
                .foregroundStyle(hover ? Color.black : Color.white)
                .background(RoundedRectangle(cornerRadius: 4).fill(hover ? Color.white : Color.black.opacity(0.45)))
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(Color.white.opacity(0.85), lineWidth: 1.5))
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
        .help("Skip (S)")
    }
}

private struct NextEpisodeCard: View {
    let next: PlayItem
    let secondsLeft: Double
    let play: () -> Void
    let watchCredits: () -> Void

    var body: some View {
        HStack(spacing: 16) {
            ZStack {
                RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(0.08))
                if let thumb = next.thumb {
                    AsyncImage(url: thumb) { img in img.resizable().scaledToFill() } placeholder: { Color.clear }
                }
            }
            .frame(width: 150, height: 84)
            .clipShape(RoundedRectangle(cornerRadius: 6))

            VStack(alignment: .leading, spacing: 4) {
                Text(next.season.map { s in "Up next · S\(s):E\(next.episode ?? 0)" } ?? "Up next")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(Theme.accent)
                Text(next.episodeTitle ?? next.subtitle)
                    .font(.system(size: 16, weight: .semibold))
                    .lineLimit(1)
                HStack(spacing: 10) {
                    Button(action: play) {
                        ZStack(alignment: .leading) {
                            GeometryReader { g in
                                Rectangle().fill(Color.white.opacity(0.35))
                                    .frame(width: g.size.width * (1 - secondsLeft / 10))
                            }
                            HStack(spacing: 6) {
                                Image(systemName: "play.fill").font(.system(size: 12))
                                Text("Next Episode").font(.system(size: 13, weight: .bold))
                            }
                            .padding(.horizontal, 14)
                        }
                        .frame(width: 150, height: 32)
                        .foregroundStyle(.black)
                        .background(Color.white)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                    }
                    .buttonStyle(.plain)
                    Button("Watch Credits", action: watchCredits)
                        .buttonStyle(.plain)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.8))
                }
                .padding(.top, 4)
            }
        }
        .padding(14)
        .foregroundStyle(.white)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color(hex: 0x181818).opacity(0.94)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.white.opacity(0.08)))
        .shadow(color: .black.opacity(0.5), radius: 20, y: 8)
    }
}

private struct ErrorOverlay: View {
    let message: String
    let back: () -> Void
    var body: some View {
        VStack(spacing: 16) {
            Text("This file can't be played").font(.system(size: 24, weight: .bold))
            Text(message).font(.system(size: 14)).foregroundStyle(Theme.muted).multilineTextAlignment(.center).frame(maxWidth: 520)
            Button("Go back", action: back).buttonStyle(NimbusButtonStyle(primary: true))
        }
        .foregroundStyle(.white)
        .padding(40)
    }
}

/// White icons that dim slightly on press, like the Nimbus web player.
struct IconButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.6 : 1)
            .scaleEffect(configuration.isPressed ? 0.94 : 1)
            .animation(.easeOut(duration: 0.1), value: configuration.isPressed)
    }
}
