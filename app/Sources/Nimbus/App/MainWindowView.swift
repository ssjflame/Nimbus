// The main Mac window: a title-bar strip over the web UI (WebView), the launch cover, status panels and the
// button styles shared by native screens.

import SwiftUI
import AppKit

struct MainWindowView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject private var theme = ThemeStore.shared
    @ObservedObject private var glass = GlassStore.shared
    @ObservedObject private var client = ClientMode.shared
    @Environment(\.openWindow) private var openWindow
    @Environment(\.dismissWindow) private var dismissWindow

    var body: some View {
        VStack(spacing: 0) {
            // The strip sits under the traffic lights so they never cover the Nimbus nav. In full screen there are
            // no traffic lights, so it goes away and the page/player get the whole screen.
            if !model.isFullScreen {
                TitleBarStrip()
                    .frame(height: 28)
            }
            ZStack {
                Theme.windowBackground
                content
                if let player = model.player {
                    PlayerView(model: player)
                        // A new PlayerModel must get a new video view: SwiftUI would otherwise reuse the old
                        // MPVMetalView (makeNSView not called again) and the new player never attaches to a layer
                        // — a black screen that never starts.
                        .id(ObjectIdentifier(player))
                        .transition(.opacity)
                        .zIndex(1)
                }
            }
        }
        .background(Theme.windowBackground)
        .background(GlassBackdrop())          // Transparent appearance: the system blur behind the window
        .background(WindowConfigurator())
        .ignoresSafeArea()
        .preferredColorScheme(.dark)
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didEnterFullScreenNotification)) { note in
            guard Self.isMainWindow(note.object) else { return }
            model.isFullScreen = true
            PlayerWindowManager.shared.fullScreenChanged(true)
        }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.willExitFullScreenNotification)) { note in
            guard Self.isMainWindow(note.object) else { return }
            model.isFullScreen = false
            PlayerWindowManager.shared.fullScreenChanged(false)
        }
        .onAppear {
            model.openMainWindowAction = { openWindow(id: "main") }
            if model.launchedHidden {
                model.launchedHidden = false
                // Opened at login: stay in the menu bar — unless closing the window is set to quit Nimbus.
                if UserDefaults.standard.object(forKey: AlwaysOnKeys.keepSharing) as? Bool ?? true {
                    dismissWindow(id: "main")
                }
            }
        }
    }

    private static func isMainWindow(_ object: Any?) -> Bool {
        guard let window = object as? NSWindow else { return false }
        return window.identifier?.rawValue.hasPrefix("main") == true || window.title == "Nimbus"
    }

    @ViewBuilder
    private var content: some View {
        if client.isClient {
            clientContent
        } else {
            serverContent
        }
    }

    /// Connected to another Nimbus server: its pages, or what's happening while we look for it.
    @ViewBuilder
    private var clientContent: some View {
        if client.status == .connected, let url = client.startURL, let active = client.activeURL {
            NimbusWebView(url: url)
                .overlay(LaunchCover())
                .id("remote " + active.absoluteString)
        } else if client.status == .unreachable {
            StatusPanel(title: "Can't reach \(client.serverName)",
                        message: client.canUseAnywhere
                            ? "Nimbus will keep trying, at home and over the internet. Check that the server is on and connected to the internet."
                            : "Nimbus will keep trying. Check that the server is on and that this Mac is on the same Wi-Fi, or connected through Tailscale.",
                        spinning: false) {
                HStack(spacing: 12) {
                    Button("Try Again") { client.probe(keepCurrent: false) }
                        .buttonStyle(NimbusButtonStyle(primary: true))
                    Button("Use This Mac's Own Library") { model.leaveServer(signOut: false) }
                        .buttonStyle(NimbusButtonStyle(primary: false))
                }
            }
        } else {
            StatusPanel(title: "Connecting to \(client.serverName)…", message: "", spinning: true) { EmptyView() }
        }
    }

    @ViewBuilder
    private var serverContent: some View {
        switch model.serverState {
        case .running(let port, _):
            if let url = URL(string: "http://127.0.0.1:\(port)/") {
                NimbusWebView(url: url)
                    .overlay(LaunchCover())
                    .id(port)
            }
        case .failed(let message):
            StatusPanel(title: "Nimbus couldn't start", message: message, spinning: false) {
                HStack(spacing: 12) {
                    Button("Try Again") { model.restartServer() }
                        .buttonStyle(NimbusButtonStyle(primary: true))
                    Button("Choose Nimbus Folder…") { model.chooseFolder() }
                        .buttonStyle(NimbusButtonStyle(primary: false))
                    Button("Show Log") { model.openLog() }
                        .buttonStyle(NimbusButtonStyle(primary: false))
                }
            }
        case .starting, .idle:
            StatusPanel(title: "Starting Nimbus…", message: model.driveStatus, spinning: true) { EmptyView() }
        }
    }
}

/// Covers a freshly created web view until its page has real content on screen (boot.js posts "ready"), so the window
/// never shows an empty WKWebView or a blank layout: the app icon on the scheme's background (translucent with the
/// Transparent appearance), then a short crossfade into the page. Lifts by itself after 3 s if the page never says so.
/// A new web view (`.id` changes: another port or server) gets a new cover.
struct LaunchCover: View {
    static let pageReady = Notification.Name("NimbusPageReady")
    @State private var shown = true
    @ObservedObject private var glass = GlassStore.shared
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack {
            if shown {
                ZStack {
                    Theme.windowBackground
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable()
                        .frame(width: 96, height: 96)
                        .shadow(color: Theme.accent.opacity(0.25), radius: 24)
                }
                .transition(.opacity)
                .allowsHitTesting(true)
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: Self.pageReady)) { _ in hide() }
        .task {
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            hide()
        }
    }

    private func hide() {
        guard shown else { return }
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.25)) { shown = false }
    }
}

private struct StatusPanel<Actions: View>: View {
    let title: String
    let message: String
    let spinning: Bool
    @ViewBuilder let actions: () -> Actions

    var body: some View {
        VStack(spacing: 18) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 96, height: 96)
                .shadow(color: Theme.accent.opacity(0.25), radius: 24)
            Text(title)
                .font(.nimbus(24, weight: .bold))
                .foregroundStyle(Theme.text)
                .multilineTextAlignment(.center)
            Text(message)
                .font(.nimbus(14))
                .foregroundStyle(Theme.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: 520)
            if spinning {
                ProgressView().controlSize(.small).tint(Theme.accent)
            }
            actions()
        }
        .padding(40)
    }
}

/// White "Play"-style pill / grey translucent pill, like the Nimbus web buttons.
struct NimbusButtonStyle: ButtonStyle {
    let primary: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.nimbus(14, weight: .semibold))
            .padding(.horizontal, 18)
            .padding(.vertical, 9)
            .foregroundStyle(primary ? Color.black : Color.white)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(primary ? Color.white.opacity(configuration.isPressed ? 0.75 : 1) : Color.white.opacity(configuration.isPressed ? 0.3 : 0.2))
            )
            .modifier(PressFeedback(pressed: configuration.isPressed))
    }
}

/// The same press as the web app: a quick dip (90 ms) while held and a soft spring back on release.
/// Use `PressableButtonStyle` for custom-drawn buttons that should keep their own look.
struct PressFeedback: ViewModifier {
    let pressed: Bool
    var depth: CGFloat = 0.955
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    func body(content: Content) -> some View {
        content
            .scaleEffect(pressed && !reduceMotion ? depth : 1)
            .brightness(pressed ? -0.06 : 0)
            .animation(pressed ? .easeOut(duration: 0.09) : .spring(response: 0.26, dampingFraction: 0.62), value: pressed)
    }
}

/// A plain button (no chrome) that still gives under the pointer. Wide rows / cards: pass depth 0.98.
struct PressableButtonStyle: ButtonStyle {
    var depth: CGFloat = 0.955
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .contentShape(Rectangle())
            .modifier(PressFeedback(pressed: configuration.isPressed, depth: depth))
    }
}

/// The 28-pt strip under the traffic lights: drag to move the window, double-click does what the user chose in
/// System Settings → Desktop & Dock ("Double-click a window's title bar to zoom / minimise / do nothing").
struct TitleBarStrip: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { DragView() }
    func updateNSView(_ nsView: NSView, context: Context) {}

    final class DragView: NSView {
        private var themeObserver: NSObjectProtocol?
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if themeObserver == nil {
                themeObserver = NotificationCenter.default.addObserver(forName: .nimbusThemeChanged, object: nil, queue: .main) { [weak self] _ in
                    MainActor.assumeIsolated { self?.needsDisplay = true }
                }
            }
        }
        deinit { if let o = themeObserver { NotificationCenter.default.removeObserver(o) } }
        override var mouseDownCanMoveWindow: Bool { true }
        override var isOpaque: Bool { !GlassStore.shared.on }
        override func draw(_ dirtyRect: NSRect) {
            if GlassStore.shared.on { NSColor.clear.setFill(); dirtyRect.fill(using: .copy) }
            Theme.nsWindowFill.setFill()
            dirtyRect.fill(using: .sourceOver)
        }
        override func mouseDown(with event: NSEvent) {
            guard let window else { return }
            if event.clickCount == 2 {
                switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") {
                case "Minimize": window.performMiniaturize(nil)
                case "None": break
                default: window.performZoom(nil)
                }
            } else {
                window.performDrag(with: event)
            }
        }
    }
}

/// Reaches the NSWindow behind the SwiftUI scene once, to make sure it supports native full screen
/// (green button, ⌃⌘F) and resizes freely. Frame saving/restoring is left entirely to SwiftUI.
struct WindowConfigurator: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { Probe() }
    func updateNSView(_ nsView: NSView, context: Context) {}

    final class Probe: NSView {
        private var themeObserver: NSObjectProtocol?
        /// Transparent appearance: a clear, non-opaque window lets the desktop (and the blur view) show through.
        static func applyGlass(_ window: NSWindow?) {
            guard let window else { return }
            let glass = GlassStore.shared.on
            window.isOpaque = !glass
            window.backgroundColor = glass ? .clear : Theme.nsBackground
            window.hasShadow = true
            window.invalidateShadow()
        }
        deinit { if let o = themeObserver { NotificationCenter.default.removeObserver(o) } }
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard let window else { return }
            if themeObserver == nil {
                themeObserver = NotificationCenter.default.addObserver(forName: .nimbusThemeChanged, object: nil, queue: .main) { [weak window] _ in
                    MainActor.assumeIsolated { Probe.applyGlass(window) }
                }
            }
            window.collectionBehavior.insert(.fullScreenPrimary)
            window.collectionBehavior.remove(.fullScreenAuxiliary)
            window.styleMask.insert(.resizable)
            Probe.applyGlass(window)
            if window.styleMask.contains(.fullScreen) {
                Task { @MainActor in AppModel.shared.isFullScreen = true }
            }
        }
    }
}
