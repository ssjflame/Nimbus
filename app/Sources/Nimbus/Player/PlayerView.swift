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

            if let osd = model.osdText {
                VStack {
                    Text(osd)
                        .font(.system(size: 14, weight: .semibold))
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
            .animation(.easeOut(duration: 0.2), value: model.osdText)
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

                Menu {
                    ForEach(model.availableViewModes, id: \.self) { mode in
                        Button { model.applyViewMode(mode, announce: true) } label: {
                            if mode == model.viewMode { Label(mode.label, systemImage: "checkmark") } else { Text(mode.label) }
                        }
                    }
                } label: {
                    Image(systemName: model.viewMode == .fit || model.viewMode == .original
                          ? "rectangle.arrowtriangle.2.outward" : "rectangle.arrowtriangle.2.inward")
                        .font(.system(size: 21))
                } primaryAction: {
                    model.cycleViewMode()
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .fixedSize()
                .help("Picture: \(model.viewMode.label) — click to cycle (Z), hold for options")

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

/// Compact Netflix-style track menu: Audio and Subtitles side by side, each a short scrolling list with your
/// languages first and the rest folded under "Other languages (N)". Keyboard: ↑/↓ move, ←/→ switch column,
/// Return picks, Esc closes the menu (not the player).
private struct TrackMenu: View {
    @ObservedObject var model: PlayerModel
    @State private var showOtherSubs = false
    @State private var showOtherAudio = false
    @State private var query = ""
    @State private var column = 1                 // 0 = audio, 1 = subtitles
    @State private var cursor: Int?
    @FocusState private var focused: Bool

    static let rowHeight: CGFloat = 46
    static let maxRows: CGFloat = 5.5
    static let columnWidth: CGFloat = 290

    var body: some View {
        HStack(alignment: .top, spacing: 26) {
            trackColumn(title: "Audio", index: 0, rows: audioRows) {
                Toggle(isOn: Binding(get: { AppModel.shared.spatialAudio }, set: { AppModel.shared.spatialAudio = $0 })) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Spatial Audio").font(.system(size: 12, weight: .semibold))
                        Text("Virtual surround on MacBook speakers & AirPods").font(.system(size: 10.5)).foregroundStyle(Theme.muted)
                    }
                }
                .toggleStyle(.switch).controlSize(.small).tint(Theme.accent)
            }
            trackColumn(title: "Subtitles", index: 1, rows: subRows) {
                SubtitleFooter(model: model)
            }
        }
        .padding(.horizontal, 22).padding(.vertical, 18)
        .foregroundStyle(.white)
        .background(Color(hex: 0x181818))
        .preferredColorScheme(.dark)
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
        .onKeyPress(.leftArrow) { switchColumn(0); return .handled }
        .onKeyPress(.rightArrow) { switchColumn(1); return .handled }
        .onKeyPress(.return) { activateCursor(); return .handled }
        .onKeyPress(.escape) { model.showTrackMenu = false; return .handled }
    }

    // MARK: rows

    enum Row: Hashable {
        case off
        case track(MediaTrack)
        case fold(count: Int, open: Bool)
        case loading(String)
    }

    private var subRows: [Row] {
        if !model.tracksLoaded { return [.off, .loading("Loading…")] }
        if model.subtitleTracks.isEmpty { return [.off, .loading("No subtitles in this file")] }
        if !query.isEmpty { return [.off] + TrackOrdering.filter(model.subtitleTracks, query: query).map { .track($0) } }
        let g = model.subtitleGroups
        var rows: [Row] = [.off] + g.top.map { .track($0) }
        if TrackOrdering.shouldFold(g) {
            rows.append(.fold(count: g.other.count, open: showOtherSubs))
            if showOtherSubs { rows += g.other.map { .track($0) } }
        } else {
            rows += g.other.map { .track($0) }
        }
        return rows
    }

    private var audioRows: [Row] {
        if model.audioTracks.isEmpty { return [.loading("Loading…")] }
        let g = model.audioGroups
        var rows: [Row] = g.top.map { .track($0) }
        if TrackOrdering.shouldFold(g) {
            rows.append(.fold(count: g.other.count, open: showOtherAudio))
            if showOtherAudio { rows += g.other.map { .track($0) } }
        } else {
            rows += g.other.map { .track($0) }
        }
        return rows
    }

    private func rows(for index: Int) -> [Row] { index == 0 ? audioRows : subRows }

    private func isSelected(_ row: Row, column index: Int) -> Bool {
        switch row {
        case .off: return !model.subtitleTracks.contains(where: \.selected)
        case .track(let t): return t.selected
        default: return false
        }
    }

    private func activate(_ row: Row, column index: Int) {
        switch row {
        case .off: model.selectSubtitle(nil)
        case .track(let t): if index == 0 { model.selectAudio(t.id) } else { model.selectSubtitle(t.id) }
        case .fold:
            withAnimation(.easeOut(duration: 0.15)) {
                if index == 0 { showOtherAudio.toggle() } else { showOtherSubs.toggle() }
            }
        case .loading: break
        }
    }

    // MARK: keyboard

    private func move(_ delta: Int) {
        let list = rows(for: column)
        guard !list.isEmpty else { return }
        let start = cursor ?? list.firstIndex(where: { isSelected($0, column: column) }) ?? 0
        cursor = min(max(start + (cursor == nil ? 0 : delta), 0), list.count - 1)
    }

    private func switchColumn(_ index: Int) {
        guard index != column else { return }
        column = index
        cursor = nil
        move(0)
    }

    private func activateCursor() {
        let list = rows(for: column)
        guard let c = cursor, list.indices.contains(c) else { return }
        activate(list[c], column: column)
    }

    // MARK: layout

    @ViewBuilder
    private func trackColumn<Footer: View>(title: String, index: Int, rows: [Row],
                                      @ViewBuilder footer: () -> Footer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.system(size: 16, weight: .bold))
            if index == 1 && model.subtitleTracks.count > 12 {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(Theme.muted)
                    TextField("Search languages", text: $query)
                        .textFieldStyle(.plain)
                        .font(.system(size: 12))
                }
                .padding(.horizontal, 8).padding(.vertical, 5)
                .background(RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(0.08)))
            }
            ScrollViewReader { proxy in
                ScrollView(.vertical, showsIndicators: true) {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(rows.enumerated()), id: \.element) { i, row in
                            rowView(row, column: index, highlighted: column == index && cursor == i)
                                .id(row)
                        }
                    }
                }
                .frame(width: Self.columnWidth, height: min(CGFloat(rows.count), Self.maxRows) * Self.rowHeight)
                .onAppear {
                    if let sel = rows.first(where: { isSelected($0, column: index) }) {
                        proxy.scrollTo(sel, anchor: .center)
                    }
                }
                .onChange(of: cursor) { _, c in
                    guard column == index, let c, rows.indices.contains(c) else { return }
                    withAnimation(.easeOut(duration: 0.12)) { proxy.scrollTo(rows[c], anchor: .center) }
                }
            }
            Divider().overlay(Color.white.opacity(0.12))
            footer()
        }
        .frame(width: Self.columnWidth, alignment: .leading)
    }

    @ViewBuilder
    private func rowView(_ row: Row, column index: Int, highlighted: Bool) -> some View {
        switch row {
        case .loading(let text):
            Text(text).font(.system(size: 12)).foregroundStyle(Theme.muted)
                .frame(height: Self.rowHeight, alignment: .leading)
                .padding(.leading, 34)
        case .fold(let count, let open):
            Button { activate(row, column: index) } label: {
                HStack(spacing: 8) {
                    Image(systemName: open ? "chevron.down" : "chevron.right")
                        .font(.system(size: 11, weight: .bold)).frame(width: 16)
                    Text("Other languages (\(count))").font(.system(size: 13, weight: .semibold))
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 8)
                .frame(height: Self.rowHeight)
                .contentShape(Rectangle())
                .foregroundStyle(.white.opacity(0.8))
                .background(RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(highlighted ? 0.12 : 0)))
            }
            .buttonStyle(.plain)
        case .off:
            TrackRow(title: "Off", detail: "", selected: isSelected(row, column: index), highlighted: highlighted) {
                activate(row, column: index)
            }
        case .track(let t):
            TrackRow(title: t.label, detail: t.detail, selected: t.selected, highlighted: highlighted) {
                activate(row, column: index)
            }
        }
    }
}

/// Style (Nimbus / Original) and timing, compact, under the subtitle list.
private struct SubtitleFooter: View {
    @ObservedObject var model: PlayerModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Text("Style").font(.system(size: 12, weight: .semibold))
                Picker("Style", selection: Binding(get: { model.subtitleMode }, set: { model.setSubtitleMode($0) })) {
                    ForEach(SubtitleMode.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented).labelsHidden().controlSize(.small).frame(width: 150)
            }
            .help(model.subtitleMode == .nimbus ? "Your Nimbus subtitle style, also on built-in tracks"
                                                 : "Built-in tracks keep their own look and placement")
            if model.subtitleTracks.contains(where: \.selected) {
                HStack(spacing: 6) {
                    Text("Timing").font(.system(size: 12, weight: .semibold))
                    Button("−0.5") { model.nudgeSubtitles(-0.5) }
                    Button("−0.1") { model.nudgeSubtitles(-0.1) }
                    Text(String(format: "%+.1fs", model.subDelay))
                        .font(.system(size: 12, weight: .semibold).monospacedDigit())
                        .frame(minWidth: 44)
                    Button("+0.1") { model.nudgeSubtitles(0.1) }
                    Button("+0.5") { model.nudgeSubtitles(0.5) }
                    Button { model.resetSubtitleDelay() } label: { Image(systemName: "arrow.counterclockwise") }
                        .help("Reset timing")
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
            }
        }
    }
}

private struct TrackRow: View {
    let title: String
    let detail: String
    let selected: Bool
    var highlighted: Bool = false
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            HStack(alignment: .center, spacing: 10) {
                Image(systemName: "checkmark")
                    .font(.system(size: 12, weight: .bold))
                    .opacity(selected ? 1 : 0)
                    .frame(width: 16)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title)
                        .font(.system(size: 13.5, weight: selected ? .semibold : .regular))
                        .lineLimit(1)
                    if !detail.isEmpty {
                        Text(detail).font(.system(size: 10.5)).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8)
            .frame(maxWidth: .infinity, minHeight: TrackMenu.rowHeight, maxHeight: TrackMenu.rowHeight, alignment: .leading)
            .contentShape(Rectangle())
            .foregroundStyle(selected ? Color.white : Color.white.opacity(0.72))
            .background(RoundedRectangle(cornerRadius: 6).fill(Color.white.opacity(highlighted ? 0.12 : hover ? 0.07 : 0)))
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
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
