import SwiftUI
import AppKit

/// Netflix-style controls over the mpv video, in Nimbus's colours.
struct PlayerView: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared
    @State private var width: CGFloat = 1280
    @State private var height: CGFloat = 800

    /// Docked side panels sit between the title bar and the control bar, flush with the right edge.
    static let dockTop: CGFloat = 92
    static let dockBottom: CGFloat = 112
    /// Wide windows give the picture the rest of the width instead of covering it with the Episodes panel.
    private var shrinkForEpisodes: Bool { model.showEpisodes && width >= 1400 }

    var body: some View {
        // The player always takes exactly the space it's given. Nothing inside may make it report a bigger size:
        // that used to happen with the loading art (a "fill" image reports the filled size), and the whole window
        // was then laid out wider than the screen — title and buttons cut off on both sides.
        GeometryReader { g in
            content
                .frame(width: g.size.width, height: g.size.height)
                .clipped()
                .onAppear { width = g.size.width; height = g.size.height }
                .onChange(of: g.size.width) { _, w in width = w }
                .onChange(of: g.size.height) { _, h in height = h }
                // Docked panels may use the height between the title bar and the control bar, never more: on a small
                // window their lists scroll instead of running under the controls or off the window.
                .environment(\.playerPanelMaxHeight, max(160, height - Self.dockTop - Self.dockBottom))
        }
        .preferredColorScheme(.dark)
        .ignoresSafeArea()
    }

    private var content: some View {
        ZStack {
            Color.black
            // The controls are overlays and never shrink the picture (Fit stays centred) — except the Episodes panel
            // on a wide window, which takes its own column.
            MPVVideoView(model: model)
                .padding(.trailing, shrinkForEpisodes ? EpisodesPanel.width : 0)
                .animation(.spring(response: 0.32, dampingFraction: 0.9), value: shrinkForEpisodes)
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture(count: 2) { model.toggleFullScreen() }
                .onTapGesture { model.togglePause() }

            if model.loading && model.errorText == nil {
                LoadingOverlay(art: model.request.backdrop ?? model.item.thumb,
                               title: model.request.title, subtitle: model.item.subtitle, stage: model.loadStage)
                    .transition(.opacity)
                    .allowsHitTesting(false)
            } else if model.buffering && !model.switching && model.errorText == nil {
                VStack(spacing: 10) {
                    ProgressView()
                        .controlSize(.large)
                        .tint(Theme.accent)
                    if let pct = model.cachePercent {
                        Text("Buffering \(pct)%")
                            .font(.nimbus(13, weight: .semibold).monospacedDigit())
                            .foregroundStyle(.white.opacity(0.85))
                    }
                }
                .allowsHitTesting(false)
            }

            if let error = model.errorText {
                ErrorOverlay(message: error, retry: model.canRetry ? { model.retry() } : nil) { model.close() }
            }

            if let osd = model.osdText {
                VStack {
                    Text(osd)
                        .font(.nimbus(14, weight: .semibold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 14).padding(.vertical, 8)
                        .background(Capsule().fill(Color.black.opacity(0.7)))
                        .padding(.top, 96)
                    Spacer()
                }
                .transition(.opacity)
                .allowsHitTesting(false)
            }

            VStack(spacing: 0) {
                TopBar(model: model)
                Spacer()
                BottomArea(model: model)
            }
            .opacity(model.controlsVisible ? 1 : 0)
            .allowsHitTesting(model.controlsVisible)

            if model.showTrackMenu {
                // click anywhere else to close
                Color.black.opacity(0.001)
                    .contentShape(Rectangle())
                    .onTapGesture { withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showTrackMenu = false } }
                // docked: flush right, just above the control bar, as tall as its content
                VStack {
                    Spacer(minLength: Self.dockTop)
                    HStack {
                        Spacer()
                        TrackMenu(model: model)
                    }
                }
                .padding(.bottom, Self.dockBottom)
                .transition(.move(edge: .trailing).combined(with: .opacity))
                .zIndex(5)
            }

            if model.showQualityMenu {
                Color.black.opacity(0.001)
                    .contentShape(Rectangle())
                    .onTapGesture { withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showQualityMenu = false } }
                VStack {
                    if model.qualityMenuFromTop { Spacer().frame(height: Self.dockTop) } else { Spacer(minLength: Self.dockTop) }
                    HStack {
                        Spacer()
                        QualityMenu(model: model)
                    }
                    if model.qualityMenuFromTop { Spacer(minLength: Self.dockBottom) }
                }
                .padding(.bottom, model.qualityMenuFromTop ? 0 : Self.dockBottom)
                .transition(.move(edge: .trailing).combined(with: .opacity))
                .zIndex(5)
            }

            if model.showEpisodes {
                // A click on the picture closes the panel; the top bar and the controls stay usable.
                Color.black.opacity(0.001)
                    .contentShape(Rectangle())
                    .onTapGesture { withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showEpisodes = false } }
                    .padding(.top, Self.dockTop)
                    .padding(.bottom, Self.dockBottom)
                    .padding(.trailing, EpisodesPanel.width)
                // docked: flush with the right edge, full height between the title bar and the control bar
                HStack(alignment: .top, spacing: 0) {
                    Spacer(minLength: 0)
                    EpisodesPanel(model: model)
                }
                .padding(.top, Self.dockTop)
                .padding(.bottom, Self.dockBottom)
                .transition(.move(edge: .trailing).combined(with: .opacity))
                .zIndex(6)
            }

            // Skip Intro / Next Episode stay visible (and clickable) even when the controls are hidden.
            VStack {
                Spacer()
                HStack {
                    Spacer()
                    if let label = model.skipLabel {
                        SkipButton(label: label) { model.skip() }
                            .transition(.opacity)
                    } else if model.showNextCard, let next = model.nextItem {
                        NextEpisodeCard(next: next,
                                        play: { model.playNext() },
                                        watchCredits: { model.watchCredits() })
                            .transition(.opacity.combined(with: .move(edge: .trailing)))
                    }
                }
                .padding(.trailing, 40)
                .padding(.bottom, model.controlsVisible ? 130 : 48)
            }
            .animation(.easeOut(duration: 0.25), value: model.skipLabel)
            .animation(.easeOut(duration: 0.2), value: model.osdText)
            .animation(.easeOut(duration: 0.25), value: model.showNextCard)
        }
        .overlay(alignment: .topLeading) {
            if model.showDebugHUD {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Subtitle debug (⌥⌘D)").font(.nimbus(11, weight: .bold))
                    ForEach(model.debugLines, id: \.self) { Text($0) }
                }
                .font(.nimbus(10.5, design: .monospaced))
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
    }
}

// MARK: top

private struct TopBar: View {
    @ObservedObject var model: PlayerModel

    /// "4K · HDR10" → "HDR10": the resolution is on the Quality badge next to it.
    private var hdrOnly: String? {
        guard let l = model.hdrLabel else { return nil }
        let parts = l.components(separatedBy: " · ")
        let res: Set<String> = ["4K", "1080p", "720p"]
        let rest = parts.filter { !res.contains($0) && !($0.hasSuffix("p") && Int($0.dropLast()) != nil) }
        return rest.isEmpty ? nil : rest.joined(separator: " · ")
    }

    var body: some View {
        HStack(alignment: .center, spacing: 18) {
            Button { model.close() } label: {
                Image(systemName: "arrow.left")
                    .font(.nimbus(22, weight: .semibold))
                    .frame(width: 44, height: 44)
            }
            .buttonStyle(IconButtonStyle())
            .help("Back to Nimbus")

            VStack(alignment: .leading, spacing: 2) {
                Text(model.item.title)
                    .font(.nimbus(18, weight: .bold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                if !model.item.subtitle.isEmpty {
                    Text(model.item.subtitle)
                        .font(.nimbus(13))
                        .foregroundStyle(Theme.muted)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
            }
            .help(model.item.subtitle.isEmpty ? model.item.title : "\(model.item.title) · \(model.item.subtitle)")
            Spacer(minLength: 12)
            if let hdr = hdrOnly, !hdr.isEmpty {
                Text(hdr)
                    .font(.nimbus(11, weight: .bold))
                    .padding(.horizontal, 7).padding(.vertical, 3)
                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(Color.white.opacity(0.5), lineWidth: 1))
                    .foregroundStyle(.white.opacity(0.85))
                    .lineLimit(1)
                    .fixedSize()
            }
            // the resolution badge opens the Quality menu (same as the control-bar button)
            QualityBadge(model: model, fromTop: true)
                .opacity(model.showEpisodes ? 0 : 1)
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
                         shown: model.controlsVisible,
                         preview: model.previews == nil ? nil : { t in model.previewImage(at: t) },
                         onScrub: { t in model.scrub(to: t) }) { t in
                    model.seek(to: t)
                }
                Text(formatTime(max(0, model.duration - model.position)))
                    .font(.nimbus(14, weight: .medium).monospacedDigit())
                    .foregroundStyle(.white)
                    .lineLimit(1)
                    .fixedSize()
                    .frame(minWidth: 56, alignment: .trailing)
            }
            HStack(spacing: 22) {
                Button { model.togglePause() } label: {
                    Image(systemName: model.paused ? "play.fill" : "pause.fill").font(.nimbus(26))
                }
                .buttonStyle(IconButtonStyle()).help(model.paused ? "Play (space)" : "Pause (space)")

                Button { model.seek(by: -10) } label: {
                    Image(systemName: "gobackward.10").font(.nimbus(24))
                }
                .buttonStyle(IconButtonStyle()).help("Back 10 seconds (←)")

                Button { model.seek(by: 10) } label: {
                    Image(systemName: "goforward.10").font(.nimbus(24))
                }
                .buttonStyle(IconButtonStyle()).help("Forward 10 seconds (→)")

                VolumeControl(model: model)

                Spacer(minLength: 12)

                // The centre title is the first thing to give way on a narrow window (ellipsis, full text on hover);
                // the buttons on either side keep their size.
                Text(model.item.subtitle.isEmpty ? model.item.title : "\(model.item.title)  ·  \(model.item.subtitle)")
                    .font(.nimbus(15, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .foregroundStyle(.white.opacity(0.9))
                    .layoutPriority(-1)
                    .help(model.item.subtitle.isEmpty ? model.item.title : "\(model.item.title) · \(model.item.subtitle)")

                Spacer(minLength: 12)

                // Right group: Quality, audio/subtitles, for series Episodes and Next episode, then — always at the
                // far right — full screen.
                QualityBadge(model: model, fromTop: false)

                Button {
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.86)) { model.showTrackMenu.toggle() }
                } label: {
                    Image(systemName: model.showTrackMenu ? "captions.bubble.fill" : "captions.bubble").font(.nimbus(22))
                }
                .buttonStyle(IconButtonStyle())
                .help("Audio, subtitles & picture (S for subtitles on/off)")

                if model.hasEpisodes {
                    Button {
                        withAnimation(.spring(response: 0.32, dampingFraction: 0.86)) { model.toggleEpisodes() }
                    } label: {
                        Image(systemName: model.showEpisodes ? "rectangle.stack.fill" : "rectangle.stack").font(.nimbus(21))
                            .foregroundStyle(model.showEpisodes ? Theme.accent : Color.white)
                    }
                    .buttonStyle(IconButtonStyle()).help("Episodes (E)")
                }

                if model.hasNext {
                    Button { model.playNext() } label: {
                        Image(systemName: "forward.end.fill").font(.nimbus(22))
                    }
                    .buttonStyle(IconButtonStyle()).help("Next episode")
                }

                AirPlayButton(controller: model.airplay)
                    .frame(width: 30, height: 26)
                    .help("AirPlay")

                Button { model.toggleFullScreen() } label: {
                    Image(systemName: model.isFullScreen ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                        .font(.nimbus(21, weight: .semibold))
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
    /// false while the controls are faded out: a hover that never got its "ended" (the bar stopped taking the
    /// mouse when it faded) must not leave the time bubble / big knob stuck on screen.
    var shown: Bool = true
    /// the progress-bar preview picture for a second (nil: none / not loaded yet)
    var preview: ((Double) -> CGImage?)? = nil
    var onScrub: ((Double) -> Void)? = nil
    let onSeek: (Double) -> Void
    @ObservedObject private var theme = ThemeStore.shared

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
                        .font(.nimbus(12, weight: .semibold).monospacedDigit())
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(RoundedRectangle(cornerRadius: 4).fill(Color.black.opacity(0.8)))
                        .foregroundStyle(.white)
                        .offset(x: min(max(w * f - 24, 0), w - 48), y: -26)
                }
            }
            .frame(height: active ? 6 : 4)
            // the preview picture floats above the bar as an overlay, so it never changes the bar's own size
            .overlay(alignment: .leading) {
                if let f = dragFraction ?? hoverFraction, duration > 0, let img = preview?(f * duration) {
                    Image(decorative: img, scale: 1)
                        .resizable()
                        .aspectRatio(16 / 9, contentMode: .fill)
                        .frame(width: 208, height: 117)
                        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Color.white.opacity(0.16), lineWidth: 2))
                        .shadow(color: .black.opacity(0.45), radius: 14, y: 8)
                        .fixedSize()
                        .offset(x: min(max(w * f - 104, 0), w - 208), y: -108)
                        .allowsHitTesting(false)
                        .transition(.opacity)
                }
                if let f = dragFraction ?? hoverFraction, duration > 0, preview?(f * duration) != nil {
                    // a small pointer under the picture, aimed at the exact spot on the bar
                    PreviewCaret()
                        .fill(Color.white.opacity(0.92))
                        .frame(width: 14, height: 7)
                        .shadow(color: .black.opacity(0.4), radius: 3, y: 2)
                        .fixedSize()
                        .offset(x: min(max(w * f - 7, 0), w - 14), y: -45)
                        .allowsHitTesting(false)
                }
            }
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
        .onChange(of: shown) { _, now in
            if !now { hoverFraction = nil; dragFraction = nil }
        }
    }
}

private struct VolumeControl: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared
    @State private var hovering = false

    var body: some View {
        HStack(spacing: 8) {
            Button { model.toggleMute() } label: {
                Image(systemName: icon).font(.nimbus(22)).frame(width: 30)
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

// MARK: audio, subtitles & picture panel

/// One clean panel for every playback setting, in the Nimbus web style: dark translucent material, 16 pt corners,
/// tabs (Audio | Subtitles | Picture), short scrolling lists with your languages first and the rest folded under
/// "Other languages (N)". Keyboard: ←/→ switch tab, ↑/↓ move, Return picks, Esc closes the panel (not the player).
///
///  ┌──────────────────────────────────────┐
///  │  Audio   Subtitles   Picture         │  ← tabs, accent underline slides between them
///  │──────────────────────────────────────│
///  │  ✓ English                           │  ← 15 semibold / 12 dimmed, accent checkmark
///  │    SRT · built-in                    │
///  │    English (SDH)                     │
///  │    English (Forced)                  │
///  │  ›  Other languages (33)             │  ← folds open in place, A–Z
///  │──────────────────────────────────────│
///  │  Style  [ Nimbus | Original ]        │  ← footer: style + timing −0.5 −0.1 +0.0s +0.1 +0.5 ↺
///  └──────────────────────────────────────┘
private struct TrackMenu: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared
    @State private var tab: Tab = .subtitles
    @State private var showOtherSubs = false
    @State private var showOtherAudio = false
    @State private var query = ""
    @State private var cursor: Int?
    @FocusState private var focused: Bool
    @Namespace private var tabNS

    static let rowHeight: CGFloat = 48
    static let maxRows: CGFloat = 5.5
    static let width: CGFloat = 372
    /// Tabs, dividers, search field and footer around the list.
    static let chromeHeight: CGFloat = 150
    @Environment(\.playerPanelMaxHeight) private var panelMax

    enum Tab: String, CaseIterable { case audio = "Audio", subtitles = "Subtitles", picture = "Picture" }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            tabBar
            Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1)
            if tab == .subtitles && !model.subFinder.isOpen && model.subtitleTracks.count > 12 { searchField }
            list
            Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1)
            footer
                .padding(.horizontal, 16).padding(.vertical, 12)
        }
        .frame(width: Self.width)
        .dockedPanel()
        .foregroundStyle(.white)
        .environment(\.colorScheme, .dark)
        .focusable()
        .focused($focused)
        .focusEffectDisabled()
        .onAppear {
            focused = true
            if model.subtitleGroups.other.contains(where: \.selected) { showOtherSubs = true }
            if model.audioGroups.other.contains(where: \.selected) { showOtherAudio = true }
        }
        .onKeyPress(.upArrow) { move(-1); return .handled }
        .onKeyPress(.downArrow) { move(1); return .handled }
        .onKeyPress(.leftArrow) { switchTab(-1); return .handled }
        .onKeyPress(.rightArrow) { switchTab(1); return .handled }
        .onKeyPress(.return) { activateCursor(); return .handled }
        .onKeyPress(.escape) {
            if model.subFinder.isOpen { model.closeSubtitleFinder(); cursor = nil } else { close() }
            return .handled
        }
    }

    private func close() {
        model.closeSubtitleFinder()
        withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showTrackMenu = false }
    }

    // MARK: tabs

    private var tabBar: some View {
        HStack(spacing: 4) {
            ForEach(Tab.allCases, id: \.self) { t in
                Button {
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.85)) { tab = t; cursor = nil }
                } label: {
                    VStack(spacing: 7) {
                        Text(t.rawValue)
                            .font(.nimbus(13.5, weight: tab == t ? .semibold : .medium))
                            .foregroundStyle(tab == t ? Color.white : Color.white.opacity(0.55))
                        ZStack {
                            Capsule().fill(Color.clear).frame(height: 2.5)
                            if tab == t {
                                Capsule().fill(model.accent).frame(height: 2.5)
                                    .matchedGeometryEffect(id: "tab", in: tabNS)
                            }
                        }
                    }
                    .padding(.horizontal, 10)
                    .contentShape(Rectangle())
                }
                .buttonStyle(PressableButtonStyle(depth: 0.97))
                .fixedSize()
            }
            Spacer(minLength: 0)
            Button { close() } label: {
                Image(systemName: "xmark").font(.nimbus(11, weight: .bold))
                    .foregroundStyle(.white.opacity(0.6))
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.white.opacity(0.08)))
            }
            .buttonStyle(PressableButtonStyle(depth: 0.97))
            .help("Close (Esc)")
        }
        .padding(.horizontal, 12).padding(.top, 14)
    }

    private var searchField: some View {
        HStack(spacing: 7) {
            Image(systemName: "magnifyingglass").font(.nimbus(11.5)).foregroundStyle(.white.opacity(0.5))
            TextField("Search languages", text: $query)
                .textFieldStyle(.plain)
                .font(.nimbus(12.5))
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.white.opacity(0.45)) }
                    .buttonStyle(PressableButtonStyle(depth: 0.97))
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.white.opacity(0.07)))
        .padding(.horizontal, 12).padding(.top, 12)
    }

    // MARK: rows

    enum Row: Hashable {
        case off
        case track(MediaTrack)
        case fold(count: Int, open: Bool)
        case note(String)
        case view(ViewMode)
        case find                       // "Download subtitles…"
        case back                       // finder: back to the track list
        case result(SubSearchResult)    // finder: one online subtitle
        case quality(StreamQuality)     // convert on the fly while streaming
        case streamAudio(StreamTrack)   // converting: a sound track of the file
        case burn(StreamTrack)          // converting: a picture subtitle drawn into the picture
        case burnOff
        case version(VersionOption)     // another copy of this film on a linked device
    }

    private var rows: [Row] {
        switch tab {
        case .subtitles:
            switch model.subFinder {
            case .closed: break
            case .searching: return [.back, .note("Searching OpenSubtitles & SubDL…")]
            case .failed(let msg): return [.back, .note(msg)]
            case .downloading(let r): return [.back, .note("Downloading \(r.language) · \(r.release.isEmpty ? r.provider : r.release)…")]
            case .results(let list, let note):
                let head: [Row] = [.back] + (note.map { [Row.note($0)] } ?? [])
                return head + list.map { Row.result($0) }
            }
            if !model.tracksLoaded { return [.off, .note("Loading…")] }
            if model.subtitleTracks.isEmpty { return [.off, .note("No subtitles in this file"), .find] }
            if !query.isEmpty {
                let hits = TrackOrdering.filter(model.subtitleTracks, query: query)
                return [.off] + (hits.isEmpty ? [.note("No matches")] : hits.map { .track($0) })
            }
            return [.off] + grouped(model.subtitleGroups, open: showOtherSubs) + pictureRows + [.find]
        case .audio:
            if model.isConverting && model.streamAudioTracks.count > 1 { return model.streamAudioTracks.map { .streamAudio($0) } }
            if model.audioTracks.isEmpty { return [.note("Loading…")] }
            return grouped(model.audioGroups, open: showOtherAudio)
        case .picture:
            return model.availableViewModes.map { .view($0) }
        }
    }

    /// Picture subtitles the server can draw into a converted stream (mpv shows them itself when playing the file).
    private var pictureRows: [Row] {
        guard model.isConverting, !model.streamPictureSubs.isEmpty else { return [] }
        return [.note("Picture subtitles · drawn into the picture"), .burnOff] + model.streamPictureSubs.map { .burn($0) }
    }

    private func grouped(_ g: TrackGroups, open: Bool) -> [Row] {
        var out: [Row] = g.top.map { .track($0) }
        if TrackOrdering.shouldFold(g) {
            out.append(.fold(count: g.other.count, open: open))
            if open { out += g.other.map { .track($0) } }
        } else {
            out += g.other.map { .track($0) }
        }
        return out
    }

    private func isSelected(_ row: Row) -> Bool {
        switch row {
        case .off: return !model.subtitleTracks.contains(where: \.selected)
        case .track(let t): return t.selected
        case .view(let m): return m == model.viewMode
        case .quality(let q): return q == model.streamQuality
        case .streamAudio(let t): return t.selected
        case .burn(let t): return model.streamBurnIndex == t.index
        case .burnOff: return model.streamBurnIndex == nil
        case .version(let v): return v.selected
        default: return false
        }
    }

    private func activate(_ row: Row) {
        switch row {
        case .off: withAnimation(.easeOut(duration: 0.15)) { model.selectSubtitle(nil) }
        case .track(let t):
            withAnimation(.easeOut(duration: 0.15)) {
                if tab == .audio { model.selectAudio(t.id) } else { model.selectSubtitle(t.id) }
            }
        case .fold:
            withAnimation(.spring(response: 0.3, dampingFraction: 0.88)) {
                if tab == .audio { showOtherAudio.toggle() } else { showOtherSubs.toggle() }
            }
        case .view(let m): withAnimation(.easeOut(duration: 0.15)) { model.applyViewMode(m, announce: true) }
        case .quality(let q): withAnimation(.easeOut(duration: 0.15)) { model.setStreamQuality(q) }
        case .streamAudio(let t): model.selectStreamAudio(t.index)
        case .burn(let t): model.selectStreamPictureSub(t.index)
        case .burnOff: model.selectStreamPictureSub(nil)
        case .version(let v): model.switchVersion(v)
        case .find: withAnimation(.easeOut(duration: 0.15)) { cursor = nil; model.openSubtitleFinder() }
        case .back: withAnimation(.easeOut(duration: 0.15)) { cursor = nil; model.closeSubtitleFinder() }
        case .result(let r):
            if case .results = model.subFinder { model.downloadSubtitle(r) }
        case .note: break
        }
    }

    // MARK: keyboard

    private func move(_ delta: Int) {
        let list = rows
        guard !list.isEmpty else { return }
        if let c = cursor { cursor = min(max(c + delta, 0), list.count - 1) }
        else { cursor = list.firstIndex(where: isSelected) ?? 0 }
    }

    private func switchTab(_ delta: Int) {
        let all = Tab.allCases
        guard let i = all.firstIndex(of: tab) else { return }
        let next = all[(i + delta + all.count) % all.count]
        withAnimation(.spring(response: 0.3, dampingFraction: 0.85)) { tab = next; cursor = nil }
    }

    private func activateCursor() {
        let list = rows
        guard let c = cursor, list.indices.contains(c) else { return }
        activate(list[c])
    }

    // MARK: list

    private var list: some View {
        let list = rows
        return ScrollViewReader { proxy in
            ScrollView(.vertical, showsIndicators: true) {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(list.enumerated()), id: \.element) { i, row in
                        rowView(row, highlighted: cursor == i)
                            .id(row)
                    }
                }
                .padding(.horizontal, 8).padding(.vertical, 8)
            }
            .frame(height: min(min(CGFloat(list.count), Self.maxRows) * (Self.rowHeight + 2) + 16,
                               max(Self.rowHeight + 16, panelMax - Self.chromeHeight)))
            .onAppear { scrollToSelection(proxy, list) }
            .onChange(of: tab) { _, _ in scrollToSelection(proxy, rows) }
            .onChange(of: cursor) { _, c in
                guard let c, list.indices.contains(c) else { return }
                withAnimation(.easeOut(duration: 0.12)) { proxy.scrollTo(list[c], anchor: .center) }
            }
        }
    }

    private func scrollToSelection(_ proxy: ScrollViewProxy, _ list: [Row]) {
        if let sel = list.first(where: isSelected) { proxy.scrollTo(sel, anchor: .center) }
    }

    @ViewBuilder
    private func rowView(_ row: Row, highlighted: Bool) -> some View {
        switch row {
        case .note(let text):
            Text(text).font(.nimbus(12)).foregroundStyle(.white.opacity(0.5))
                .frame(maxWidth: .infinity, minHeight: Self.rowHeight, alignment: .leading)
                .padding(.leading, 40)
        case .fold(let count, let open):
            PanelRow(title: "Other languages (\(count))", detail: nil, selected: false, highlighted: highlighted,
                     accent: model.accent, leading: open ? "chevron.down" : "chevron.right", dimmed: true) { activate(row) }
        case .off:
            PanelRow(title: "Off", detail: nil, selected: isSelected(row), highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .track(let t):
            PanelRow(title: t.label, detail: t.detail.isEmpty ? nil : t.detail, selected: t.selected,
                     highlighted: highlighted, accent: model.accent) { activate(row) }
        case .view(let m):
            PanelRow(title: m.label, detail: m.detail, selected: m == model.viewMode, highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .quality(let q):
            PanelRow(title: model.qualityTitle(q), detail: q.detail, selected: q == model.streamQuality, highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .streamAudio(let t):
            PanelRow(title: t.label, detail: nil, selected: t.selected, highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .burn(let t):
            PanelRow(title: t.label, detail: "Picture subtitle", selected: isSelected(row), highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .burnOff:
            PanelRow(title: "No picture subtitles", detail: nil, selected: isSelected(row), highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .version(let v):
            PanelRow(title: v.label, detail: v.selected ? "Playing now" : nil, selected: v.selected, highlighted: highlighted,
                     accent: model.accent) { activate(row) }
        case .find:
            PanelRow(title: "Download subtitles…", detail: "OpenSubtitles & SubDL · built-in tracks stay", selected: false,
                     highlighted: highlighted, accent: model.accent, leading: "arrow.down.circle", dimmed: true) { activate(row) }
        case .back:
            PanelRow(title: "Back to subtitles", detail: nil, selected: false, highlighted: highlighted,
                     accent: model.accent, leading: "chevron.left", dimmed: true) { activate(row) }
        case .result(let r):
            PanelRow(title: r.release.isEmpty ? r.language : "\(r.language) · \(r.release)", detail: r.detail,
                     selected: false, highlighted: highlighted, accent: model.accent,
                     leading: r.hashMatch || r.synced ? "checkmark.seal" : "arrow.down.to.line", dimmed: false) { activate(row) }
        }
    }

    // MARK: footer

    @ViewBuilder
    private var footer: some View {
        switch tab {
        case .audio:
            Toggle(isOn: Binding(get: { AppModel.shared.spatialAudio }, set: { AppModel.shared.spatialAudio = $0 })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Spatial Audio").font(.nimbus(13, weight: .semibold))
                    Text("Virtual surround on MacBook speakers & AirPods").font(.nimbus(11.5)).foregroundStyle(.white.opacity(0.55))
                }
            }
            .toggleStyle(.switch).controlSize(.small).tint(model.accent)
        case .subtitles:
            SubtitleFooter(model: model)
        case .picture:
            Text(model.viewMode == .original
                 ? "Showing the picture exactly as encoded."
                 : "Z cycles Fit → Zoom → Fill. Cropping is display-only; your file is never changed.")
                .font(.nimbus(11.5)).foregroundStyle(.white.opacity(0.55))
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// Style (Nimbus / Original) and timing, compact, under the subtitle list.
private struct SubtitleFooter: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Text("Subtitle style").font(.nimbus(13, weight: .semibold))
                PillSegment(options: SubtitleMode.allCases.map { ($0, $0.label) }, selection: model.subtitleMode,
                            accent: model.accent) { model.setSubtitleMode($0) }
                Spacer(minLength: 0)
            }
            .help(model.subtitleMode == .nimbus ? "Your Nimbus subtitle style on every track"
                                                 : "Styled tracks keep their own colours and font; Position still moves them")
            HStack(spacing: 8) {
                Text("Position").font(.nimbus(13, weight: .semibold)).padding(.trailing, 4)
                Text("Lower").font(.nimbus(11.5, weight: .medium)).foregroundStyle(.white.opacity(0.6))
                Slider(value: Binding(get: { model.subtitleRaise }, set: { model.setSubtitleRaise($0) }),
                       in: SubtitlePlacement.minUserRaisePercent...SubtitlePlacement.maxUserRaisePercent, step: 1)
                    .tint(model.accent)
                    .controlSize(.small)
                Text("Higher").font(.nimbus(11.5, weight: .medium)).foregroundStyle(.white.opacity(0.6))
                Button { model.setSubtitleRaise(0) } label: {
                    Image(systemName: "arrow.counterclockwise").font(.nimbus(11.5, weight: .semibold))
                        .foregroundStyle(.white.opacity(model.subtitleRaise == 0 ? 0.3 : 0.7))
                }
                .buttonStyle(PressableButtonStyle(depth: 0.97))
                .disabled(model.subtitleRaise == 0)
                .help("Default height")
            }
            .help(model.subtitleRaise == 0 ? "Subtitles at the default height"
                  : String(format: "Subtitles %.0f %% of the picture %@ the default", abs(model.subtitleRaise),
                           model.subtitleRaise > 0 ? "above" : "below"))
            if model.subtitleTracks.contains(where: \.selected) {
                HStack(spacing: 6) {
                    Text("Timing").font(.nimbus(13, weight: .semibold)).padding(.trailing, 4)
                    StepChip("−0.5") { model.nudgeSubtitles(-0.5) }
                    StepChip("−0.1") { model.nudgeSubtitles(-0.1) }
                    Text(String(format: "%+.1fs", model.subDelay))
                        .font(.nimbus(12.5, weight: .semibold).monospacedDigit())
                        .frame(minWidth: 46)
                    StepChip("+0.1") { model.nudgeSubtitles(0.1) }
                    StepChip("+0.5") { model.nudgeSubtitles(0.5) }
                    Spacer(minLength: 0)
                    Button { model.resetSubtitleDelay() } label: {
                        Image(systemName: "arrow.counterclockwise").font(.nimbus(11.5, weight: .semibold))
                            .foregroundStyle(.white.opacity(0.7))
                    }
                    .buttonStyle(PressableButtonStyle(depth: 0.97))
                    .help("Reset timing")
                }
            }
        }
    }
}

/// Small rounded step button for the timing row.
private struct StepChip: View {
    let title: String
    let action: () -> Void
    @State private var hover = false
    init(_ title: String, action: @escaping () -> Void) { self.title = title; self.action = action }

    var body: some View {
        Button(action: action) {
            Text(title).font(.nimbus(11.5, weight: .semibold).monospacedDigit())
                .padding(.horizontal, 8).padding(.vertical, 4)
                .background(Capsule().fill(Color.white.opacity(hover ? 0.16 : 0.09)))
        }
        .buttonStyle(PressableButtonStyle(depth: 0.97))
        .onHover { h in withAnimation(.easeOut(duration: 0.12)) { hover = h } }
    }
}

/// Two-option pill switch (Nimbus / Original) in the panel's style.
private struct PillSegment<T: Hashable>: View {
    let options: [(T, String)]
    let selection: T
    let accent: Color
    let onSelect: (T) -> Void
    @Namespace private var ns

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options.indices, id: \.self) { i in
                let value = options[i].0
                let label = options[i].1
                Button {
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) { onSelect(value) }
                } label: {
                    Text(label)
                        .font(.nimbus(12, weight: value == selection ? .semibold : .medium))
                        .foregroundStyle(value == selection ? Theme.onAccent : Color.white.opacity(0.7))
                        .padding(.horizontal, 12).padding(.vertical, 5)
                        .background {
                            if value == selection {
                                Capsule().fill(accent).matchedGeometryEffect(id: "pill", in: ns)
                            }
                        }
                        .contentShape(Capsule())
                }
                .buttonStyle(PressableButtonStyle(depth: 0.97))
            }
        }
        .padding(2)
        .background(Capsule().fill(Color.white.opacity(0.08)))
    }
}

/// One row in the panel: accent checkmark, 15 semibold title, 12 dimmed secondary line, hover highlight.
private struct PanelRow: View {
    let title: String
    let detail: String?
    let selected: Bool
    var highlighted: Bool = false
    let accent: Color
    var leading: String? = nil
    var dimmed: Bool = false
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            HStack(alignment: .center, spacing: 12) {
                Image(systemName: leading ?? "checkmark")
                    .font(.nimbus(leading == nil ? 13 : 11, weight: .bold))
                    .foregroundStyle(leading == nil ? accent : Color.white.opacity(0.6))
                    .opacity(leading != nil || selected ? 1 : 0)
                    .frame(width: 18)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.nimbus(15, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? Color.white : Color.white.opacity(dimmed ? 0.75 : 0.82))
                        .lineLimit(1)
                        .truncationMode(.tail)
                    if let detail {
                        Text(detail)
                            .font(.nimbus(12))
                            .foregroundStyle(.white.opacity(0.5))
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: TrackMenu.rowHeight, maxHeight: TrackMenu.rowHeight, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(highlighted ? accent.opacity(0.2) : Color.white.opacity(hover ? 0.07 : 0))
            )
            .contentShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
        .buttonStyle(PressableButtonStyle(depth: 0.97))
        .onHover { h in withAnimation(.easeOut(duration: 0.12)) { hover = h } }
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
                .font(.nimbus(16, weight: .semibold))
                .padding(.horizontal, 22).padding(.vertical, 11)
                .foregroundStyle(hover ? Color.black : Color.white)
                .background(RoundedRectangle(cornerRadius: 4).fill(hover ? Color.white : Color.black.opacity(0.45)))
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(Color.white.opacity(0.85), lineWidth: 1.5))
        }
        .buttonStyle(PressableButtonStyle(depth: 0.97))
        .onHover { hover = $0 }
        .help("Skip (S)")
    }
}

private struct NextEpisodeCard: View {
    let next: PlayItem
    let play: () -> Void
    let watchCredits: () -> Void
    @ObservedObject private var theme = ThemeStore.shared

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
                    .font(.nimbus(11, weight: .bold))
                    .lineLimit(1)
                    .foregroundStyle(Theme.accent)
                Text(next.episodeTitle ?? next.subtitle)
                    .font(.nimbus(16, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(maxWidth: 280, alignment: .leading)
                    .help(next.episodeTitle ?? next.subtitle)
                HStack(spacing: 10) {
                    Button(action: play) {
                        HStack(spacing: 6) {
                            Image(systemName: "play.fill").font(.nimbus(12))
                            Text("Next Episode").font(.nimbus(13, weight: .bold))
                        }
                        .padding(.horizontal, 14)
                        .frame(width: 150, height: 32)
                        .foregroundStyle(.black)
                        .background(Color.white)
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                    }
                    .buttonStyle(PressableButtonStyle(depth: 0.97))
                    Button("Watch Credits", action: watchCredits)
                        .buttonStyle(PressableButtonStyle(depth: 0.97))
                        .font(.nimbus(13, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.8))
                }
                .padding(.top, 4)
            }
        }
        .padding(14)
        .foregroundStyle(.white)
        .background(RoundedRectangle(cornerRadius: 10).fill(Theme.elevated.opacity(0.94)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.white.opacity(0.08)))
        .shadow(color: .black.opacity(0.5), radius: 20, y: 8)
    }
}

private struct ErrorOverlay: View {
    let message: String
    var retry: (() -> Void)?
    let back: () -> Void
    var body: some View {
        VStack(spacing: 16) {
            Text(retry == nil ? "This file can't be played" : "Still loading…").font(.nimbus(24, weight: .bold))
            Text(message).font(.nimbus(14)).foregroundStyle(Theme.muted).multilineTextAlignment(.center).frame(maxWidth: 520)
            HStack(spacing: 12) {
                if let retry {
                    Button("Try again", action: retry).buttonStyle(NimbusButtonStyle(primary: true))
                }
                Button("Go back", action: back).buttonStyle(NimbusButtonStyle(primary: retry == nil))
            }
        }
        .foregroundStyle(.white)
        .padding(40)
        .background(RoundedRectangle(cornerRadius: 14).fill(Color.black.opacity(0.55)))
    }
}

/// Shown from opening an episode until its first frame: the title art, dimmed, with "Loading…" and what's
/// happening right now (finding the file, opening from Google Drive, starting).
private struct LoadingOverlay: View {
    let art: URL?
    let title: String
    let subtitle: String
    let stage: String
    @ObservedObject private var theme = ThemeStore.shared
    var body: some View {
        ZStack {
            Color.black
            if let art {
                // Color.clear sets the size (exactly the space given); the art fills it as an overlay and is clipped.
                // A bare `.aspectRatio(contentMode: .fill)` image reports the *filled* size instead, which made the
                // whole player (and window content) wider than the window.
                Color.clear
                    .overlay {
                        AsyncImage(url: art) { phase in
                            if let image = phase.image {
                                image.resizable().aspectRatio(contentMode: .fill)
                            } else {
                                Color.black
                            }
                        }
                    }
                    .overlay(LinearGradient(colors: [.black.opacity(0.45), .black.opacity(0.85)], startPoint: .top, endPoint: .bottom))
                    .clipped()
            }
            VStack(spacing: 14) {
                Text(title).font(.nimbus(30, weight: .bold)).multilineTextAlignment(.center)
                    .lineLimit(2).minimumScaleFactor(0.7)
                if !subtitle.isEmpty {
                    Text(subtitle).font(.nimbus(15, weight: .medium)).foregroundStyle(.white.opacity(0.75))
                        .lineLimit(1).truncationMode(.middle)
                }
                ProgressView().controlSize(.large).tint(Theme.accent).padding(.top, 8)
                Text(stage).font(.nimbus(13, weight: .semibold)).foregroundStyle(.white.opacity(0.8))
                    .lineLimit(2).multilineTextAlignment(.center)
            }
            .frame(maxWidth: 640)
            .foregroundStyle(.white)
            .padding(40)
        }
        .ignoresSafeArea()
    }
}

/// White icons that dim slightly on press, like the Nimbus web player.
// MARK: episodes panel (spec: design/PLAYER_EPISODES.md — the web player draws the same panel in playereps.js)

/// Compact list of the show's episodes on the right edge of the player: season picker, small thumbnails,
/// one-line titles, "E3 · 23 min", a two-line synopsis. E toggles it, ↑/↓ + Return pick, Esc closes.
private struct EpisodesPanel: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared

    static let width: CGFloat = 336
    static let rowHeight: CGFloat = 76

    var body: some View {
        let seasons = model.episodeSeasons
        let season = model.shownEpisodeSeason
        let rows = model.episodes(inSeason: season)
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text("Episodes")
                    .font(.nimbus(13, weight: .heavy))
                    .foregroundStyle(.white)
                if seasons.count > 1 {
                    Menu {
                        ForEach(seasons, id: \.self) { s in
                            Button {
                                model.episodeSelection = nil
                                model.episodeSeason = s
                            } label: {
                                if s == season { Label(PlayerModel.seasonName(s), systemImage: "checkmark") } else { Text(PlayerModel.seasonName(s)) }
                            }
                        }
                    } label: {
                        Text(PlayerModel.seasonName(season))
                            .font(.nimbus(12.5, weight: .bold))
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize()
                    .padding(.horizontal, 10).padding(.vertical, 4)
                    .background(Capsule().fill(Color.white.opacity(0.1)))
                    .help("Season")
                } else {
                    Text(PlayerModel.seasonName(season))
                        .font(.nimbus(12.5, weight: .semibold))
                        .foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 0)
                Button {
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showEpisodes = false }
                } label: {
                    Image(systemName: "xmark")
                        .font(.nimbus(11, weight: .bold))
                        .foregroundStyle(Theme.muted)
                        .frame(width: 26, height: 26)
                }
                .buttonStyle(IconButtonStyle())
                .help("Close (Esc)")
            }
            .padding(.leading, 14).padding(.trailing, 8)
            .padding(.top, 10).padding(.bottom, 8)

            ScrollViewReader { proxy in
                ScrollView(.vertical) {
                    LazyVStack(spacing: 2) {
                        ForEach(rows) { row in
                            let progress = model.episodeProgress(for: row.item)
                            EpisodeRow(item: row.item,
                                       isCurrent: row.index == model.request.current,
                                       isSelected: row.index == model.episodeSelection,
                                       fraction: progress.fraction,
                                       watched: progress.finished) {
                                withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.playEpisode(at: row.index) }
                            }
                            .id(row.index)
                        }
                        if rows.isEmpty {
                            Text("No episodes in this season yet.")
                                .font(.nimbus(13))
                                .foregroundStyle(Theme.muted)
                                .padding(14)
                        }
                    }
                    .padding(.horizontal, 6)
                    .padding(.bottom, 8)
                }
                .frame(maxHeight: .infinity)
                .onAppear { proxy.scrollTo(model.request.current, anchor: .center) }
                .onChange(of: model.episodeSelection) { _, sel in
                    if let sel { withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(sel) } }
                }
                .onChange(of: season) { _, _ in
                    if let first = rows.first(where: { $0.index == model.request.current }) ?? rows.first {
                        proxy.scrollTo(first.index, anchor: .center)
                    }
                }
            }
        }
        .frame(width: Self.width)
        .frame(maxHeight: .infinity, alignment: .top)
        .dockedPanel()
    }
}

private struct EpisodeRow: View {
    let item: PlayItem
    let isCurrent: Bool
    let isSelected: Bool
    let fraction: Double
    let watched: Bool
    let action: () -> Void
    @State private var hovering = false

    private var meta: String {
        var parts: [String] = []
        if let e = item.episode { parts.append("E\(e)") }
        if let m = item.runtimeMinutes, m > 0 { parts.append("\(m) min") }
        return parts.joined(separator: " · ")
    }

    private var title: String {
        if let t = item.episodeTitle, !t.isEmpty { return t }
        if let e = item.episode { return "Episode \(e)" }
        return item.subtitle
    }

    private var fill: Color {
        if isCurrent { return Theme.accent.opacity(isSelected || hovering ? 0.24 : 0.16) }
        return Color.white.opacity(isSelected || hovering ? 0.08 : 0)
    }

    var body: some View {
        Button(action: action) {
            HStack(alignment: .top, spacing: 10) {
                thumbnail
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.nimbus(13.5, weight: .bold))
                        .foregroundStyle(isCurrent ? Theme.accent : Color.white)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .help(title)
                    HStack(spacing: 6) {
                        Text(meta)
                            .font(.nimbus(11.5, weight: .semibold))
                            .lineLimit(1)
                        if item.remote {
                            Image(systemName: "icloud")
                                .font(.nimbus(10, weight: .semibold))
                                .help("On Google Drive")
                        }
                    }
                    .foregroundStyle(Theme.muted)
                    if let overview = item.overview, !overview.isEmpty {
                        Text(overview)
                            .font(.nimbus(11.5))
                            .foregroundStyle(Theme.muted)
                            .lineLimit(2)
                            .multilineTextAlignment(.leading)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 7)
            .frame(height: EpisodesPanel.rowHeight, alignment: .top)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(fill))
            .contentShape(Rectangle())
        }
        .buttonStyle(PressableButtonStyle(depth: 0.97))
        .onHover { hovering = $0 }
    }

    private var thumbnail: some View {
        RoundedRectangle(cornerRadius: 6, style: .continuous)
            .fill(Theme.panel2)
            .frame(width: 110, height: 62)
            .overlay {
                if let thumb = item.thumb {
                    AsyncImage(url: thumb) { img in img.resizable().scaledToFill() } placeholder: { Color.clear }
                }
            }
            .overlay(alignment: .bottom) {
                if fraction > 0.01 && !watched {
                    ZStack(alignment: .leading) {
                        Rectangle().fill(Color.white.opacity(0.3))
                        Rectangle().fill(Theme.accent).frame(width: 110 * CGFloat(min(1, fraction)))
                    }
                    .frame(width: 110, height: 3)
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if watched {
                    Image(systemName: "checkmark")
                        .font(.nimbus(9, weight: .heavy))
                        .foregroundStyle(Theme.onAccent)
                        .frame(width: 18, height: 18)
                        .background(Circle().fill(Theme.accent))
                        .padding(4)
                }
            }
            .overlay(alignment: .bottomLeading) {
                if isCurrent {
                    Image(systemName: "waveform")
                        .font(.nimbus(10, weight: .bold))
                        .foregroundStyle(Theme.accent)
                        .padding(.horizontal, 5).padding(.vertical, 3)
                        .background(RoundedRectangle(cornerRadius: 4).fill(Color.black.opacity(0.6)))
                        .padding(5)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
}

// MARK: docked panels & quality

/// Side panels (Episodes, Audio/Subtitles, Quality) sit flush with the right edge: solid blurred background, rounded
/// only on the left, a soft shadow towards the picture.
private struct DockedPanel: ViewModifier {
    func body(content: Content) -> some View {
        let shape = UnevenRoundedRectangle(topLeadingRadius: 16, bottomLeadingRadius: 16, bottomTrailingRadius: 0,
                                           topTrailingRadius: 0, style: .continuous)
        content
            .background(ZStack { shape.fill(.ultraThinMaterial); shape.fill(Theme.elevated.opacity(0.86)) })
            .clipShape(shape)
            .overlay(shape.stroke(Color.white.opacity(0.08), lineWidth: 1))
            .shadow(color: .black.opacity(0.45), radius: 22, x: -8, y: 0)
            .foregroundStyle(.white)
            .environment(\.colorScheme, .dark)
    }
}

private extension View {
    func dockedPanel() -> some View { modifier(DockedPanel()) }
}

/// "Auto · 720p" / "1080p" / "4K": shows what's playing and opens the Quality menu.
private struct QualityBadge: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared
    let fromTop: Bool

    var body: some View {
        Button {
            withAnimation(.spring(response: 0.3, dampingFraction: 0.88)) {
                if model.showQualityMenu && model.qualityMenuFromTop == fromTop { model.showQualityMenu = false } else {
                    model.qualityMenuFromTop = fromTop
                    model.showQualityMenu = true
                }
            }
        } label: {
            HStack(spacing: 5) {
                Text(model.qualityBadge)
                    .font(.nimbus(12.5, weight: .heavy))
                    .lineLimit(1)
                    .fixedSize()
                if model.isConverting {
                    Image(systemName: "arrow.triangle.2.circlepath").font(.nimbus(10, weight: .bold))
                }
            }
            .foregroundStyle(model.isConverting ? model.accent : Color.white)
            .padding(.horizontal, 9).frame(height: 28)
            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Color.black.opacity(0.25)))
            .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous)
                .stroke(model.isConverting ? model.accent : Color.white.opacity(0.6), lineWidth: 1.5))
        }
        .buttonStyle(IconButtonStyle())
        .help(model.isConverting ? "\(model.qualityBadge) (converting) — Quality" : "Quality")
    }
}

/// Compact, content-sized: Version (linked copies), Auto · live step, Highest available, the sizes this file allows,
/// Data saver, and a link to this device's default in Settings. Changes never stop the picture when the server's
/// adaptive session is playing (mpv switches variants).
private struct QualityMenu: View {
    @ObservedObject var model: PlayerModel
    @ObservedObject private var theme = ThemeStore.shared
    @Environment(\.playerPanelMaxHeight) private var panelMax

    @ViewBuilder private var rows: some View {
        VStack(alignment: .leading, spacing: 0) {
            if model.versions.count > 1 {
                header("Version")
                ForEach(model.versions, id: \.path) { v in
                    QualityRow(title: v.label, detail: v.selected ? "Playing" : nil, selected: v.selected, accent: model.accent) {
                        model.showQualityMenu = false
                        model.switchVersion(v)
                    }
                }
                header("Convert to")
            }
            QualityRow(title: model.qualityTitle(.auto), detail: "Never buffers", selected: model.streamQuality == .auto,
                       accent: model.accent) { pick(.auto) }
            QualityRow(title: "Highest available", detail: (model.sourceResLabel.map { "\($0) · " } ?? "") + "the file itself",
                       selected: model.streamQuality == .original, accent: model.accent) { pick(.original) }
            ForEach(sizes, id: \.self) { q in
                QualityRow(title: q.label, detail: q.detail.replacingOccurrences(of: "About ", with: "~"),
                           selected: model.streamQuality == q, accent: model.accent) { pick(q) }
            }
            QualityRow(title: "Data saver", detail: "360p · ~0.7 Mbit/s", selected: model.streamQuality == .saver,
                       accent: model.accent) { pick(.saver) }

            UpscaleSection(upscaler: model.upscaler, accent: model.accent)
        }
    }

    private var sourceHeight: Int {
        switch model.sourceResLabel ?? "" {
        case "4K": return 2160
        case let s where s.hasSuffix("p"): return Int(s.dropLast()) ?? 0
        default: return 0
        }
    }

    private var sizes: [StreamQuality] {
        let h = sourceHeight
        return [.p1080, .p720, .p480].filter { q in
            let qh = q == .p1080 ? 1080 : q == .p720 ? 720 : 480
            return h == 0 || qh <= h + 40
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("Quality").font(.nimbus(13, weight: .heavy))
                Spacer(minLength: 0)
                Button {
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showQualityMenu = false }
                } label: {
                    Image(systemName: "xmark").font(.nimbus(11, weight: .bold))
                        .foregroundStyle(.white.opacity(0.6))
                        .frame(width: 24, height: 24)
                        .background(Circle().fill(Color.white.opacity(0.08)))
                }
                .buttonStyle(PressableButtonStyle(depth: 0.97)).help("Close (Esc)")
            }
            .padding(.leading, 16).padding(.trailing, 10).padding(.top, 12).padding(.bottom, 4)

            // On a short window the rows scroll; the header and the Settings link stay put.
            ViewThatFits(in: .vertical) {
                rows
                ScrollView(.vertical, showsIndicators: true) { rows }
            }

            Rectangle().fill(Color.white.opacity(0.08)).frame(height: 1).padding(.top, 6)
            Button { model.openQualitySettings() } label: {
                HStack(spacing: 4) {
                    Text("Default in Settings: \(model.deviceQualityName)")
                        .lineLimit(1).truncationMode(.tail)
                    Image(systemName: "chevron.right").font(.nimbus(9, weight: .bold))
                }
                .font(.nimbus(12, weight: .semibold))
                .foregroundStyle(model.accent)
                .padding(.horizontal, 16).padding(.vertical, 11)
                .contentShape(Rectangle())
            }
            .buttonStyle(PressableButtonStyle(depth: 0.97))
            .help("Settings → Playback")
        }
        .frame(width: 292)
        .frame(maxHeight: panelMax, alignment: .top)
        .dockedPanel()
        .onKeyPress(.escape) {
            withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showQualityMenu = false }
            return .handled
        }
    }

    private func header(_ text: String) -> some View {
        Text(text.uppercased())
            .font(.nimbus(10.5, weight: .heavy)).kerning(0.8)
            .foregroundStyle(.white.opacity(0.5))
            .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 3)
    }

    private func pick(_ q: StreamQuality) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.9)) { model.showQualityMenu = false }
        model.setStreamQuality(q)
    }
}

/// One compact line: tick · title · dimmed detail on the right.
private struct QualityRow: View {
    let title: String
    let detail: String?
    let selected: Bool
    let accent: Color
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: "checkmark").font(.nimbus(11.5, weight: .bold))
                    .foregroundStyle(accent).opacity(selected ? 1 : 0).frame(width: 14)
                Text(title).font(.nimbus(14, weight: selected ? .semibold : .regular)).lineLimit(1)
                Spacer(minLength: 8)
                if let detail {
                    Text(detail).font(.nimbus(11.5)).foregroundStyle(.white.opacity(0.5)).lineLimit(1)
                }
            }
            .padding(.horizontal, 10).frame(height: 36)
            .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.white.opacity(hover ? 0.07 : 0)))
            .contentShape(Rectangle())
        }
        .buttonStyle(PressableButtonStyle(depth: 0.97))
        .padding(.horizontal, 6)
        .onHover { h in withAnimation(.easeOut(duration: 0.12)) { hover = h } }
    }
}

/// Player icon buttons: the same press as everywhere else in Nimbus (quick dip, spring back — PressFeedback),
/// a little deeper because the targets are small.
struct IconButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.8 : 1)
            .modifier(PressFeedback(pressed: configuration.isPressed, depth: 0.9))
    }
}

/// "Upscaling" in the Quality menu: Off / Auto / Always and the style, applied live (Upscaler.swift).
private struct UpscaleSection: View {
    @ObservedObject var upscaler: Upscaler
    let accent: Color

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 6) {
                Text("UPSCALING").font(.nimbus(10.5, weight: .heavy)).kerning(0.8)
                    .foregroundStyle(.white.opacity(0.5))
                if upscaler.active != nil {
                    Text("✦ \(upscaler.active?.label ?? "")").font(.nimbus(10.5, weight: .bold)).foregroundStyle(accent)
                }
            }
            .padding(.horizontal, 16).padding(.top, 10).padding(.bottom, 5)

            segmented(Upscaler.Mode.allCases.map { ($0.rawValue, label($0)) }, selected: upscaler.mode.rawValue) { id in
                if let m = Upscaler.Mode(rawValue: id) { upscaler.update(mode: m) }
            }
            if upscaler.mode != .off {
                segmented(Upscaler.Preset.choices.map { ($0.rawValue, $0.label) }, selected: upscaler.preset.rawValue) { id in
                    if let p = Upscaler.Preset(rawValue: id) { upscaler.update(preset: p) }
                }
                .padding(.top, 6)
                Button {
                    upscaler.update(when: upscaler.when == .always ? .charging : .always)
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: upscaler.when == .charging ? "checkmark.square.fill" : "square")
                            .foregroundStyle(upscaler.when == .charging ? accent : .white.opacity(0.5))
                        Text("Only when charging").font(.nimbus(12.5))
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 16).padding(.vertical, 8).contentShape(Rectangle())
                }
                .buttonStyle(PressableButtonStyle(depth: 0.97))
            }
            if let why = upscaler.reason {
                Text(why).font(.nimbus(11)).foregroundStyle(.white.opacity(0.5))
                    .padding(.horizontal, 16).padding(.bottom, 4)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func label(_ m: Upscaler.Mode) -> String {
        switch m { case .off: return "Off"; case .auto: return "Auto"; case .always: return "Always" }
    }

    private func segmented(_ items: [(String, String)], selected: String, pick: @escaping (String) -> Void) -> some View {
        HStack(spacing: 4) {
            ForEach(items, id: \.0) { item in
                Button { pick(item.0) } label: {
                    Text(item.1)
                        .font(.nimbus(12, weight: item.0 == selected ? .semibold : .regular))
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .frame(maxWidth: .infinity).frame(height: 28)
                        .background(RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(item.0 == selected ? accent.opacity(0.28) : Color.white.opacity(0.06)))
                        .contentShape(Rectangle())
                }
                .buttonStyle(IconButtonStyle())
            }
        }
        .padding(.horizontal, 12)
    }
}

// MARK: layout environment

private struct PlayerPanelMaxHeightKey: EnvironmentKey {
    static let defaultValue: CGFloat = 10_000
}

extension EnvironmentValues {
    /// Height a docked side panel may use (between the title bar and the control bar) in the current window.
    var playerPanelMaxHeight: CGFloat {
        get { self[PlayerPanelMaxHeightKey.self] }
        set { self[PlayerPanelMaxHeightKey.self] = newValue }
    }
}


/// The little downward pointer under the progress-bar preview.
struct PreviewCaret: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: r.minX, y: r.minY))
        p.addLine(to: CGPoint(x: r.maxX, y: r.minY))
        p.addLine(to: CGPoint(x: r.midX, y: r.maxY))
        p.closeSubpath()
        return p
    }
}
