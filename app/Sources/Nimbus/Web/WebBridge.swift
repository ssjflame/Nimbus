import AppKit
import WebKit

/// Owns the WKWebView's delegates and the JS ↔ Swift bridge (`window.webkit.messageHandlers.nimbus`).
@MainActor
final class WebBridge: NSObject, WKNavigationDelegate, WKUIDelegate {
    private static var all: [WeakBridge] = []

    weak var webView: WKWebView?
    let baseURL: URL
    /// A watch party is on in this page (party.js): the native player reports its state and takes commands.
    var partyWatch = false

    init(baseURL: URL) {
        self.baseURL = baseURL
        super.init()
        Self.all.append(WeakBridge(self))
    }

    // MARK: messages from the page

    func handle(_ body: Any) {
        guard let msg = body as? [String: Any], let action = msg["action"] as? String else { return }
        switch action {
        case "play":
            guard let request = PlayRequest(message: msg, baseURL: baseURL) else {
                NSLog("Nimbus: couldn't read play request")
                return
            }
            PlayerWindowManager.shared.open(request, bridge: self)
        case "openExternal":
            // Web links only — never file:// or another app's URL scheme.
            if let s = msg["url"] as? String, let url = URL(string: s), ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                NSWorkspace.shared.open(url)
            }
        case "openMagnet":
            // Prowlarr results: hand a magnet link to the default torrent app (qBittorrent, Transmission…).
            if let s = msg["url"] as? String, let url = Self.magnetURL(s) {
                NSWorkspace.shared.open(url)
            }
        case "revealInFinder":
            // Paths are this Mac's own: a server this Mac is connected to has no business pointing Finder anywhere.
            guard !RemoteAuth.isClient, let p = msg["path"] as? String, p.hasPrefix("/"),
                  FileManager.default.fileExists(atPath: p) else { return }
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: p)])
        case "partyCmd":
            // party.js keeps the native player in sync during a watch party (play / pause / seek / rate / close)
            let cmd = msg["cmd"] as? String ?? ""
            if cmd == "watch" {
                partyWatch = (msg["value"] as? Bool) ?? false
                PlayerWindowManager.shared.partyPush()
            } else {
                PlayerWindowManager.shared.partyCommand(cmd, value: msg["value"])
            }
        case "playback":
            // The page's own player (#player <video>) started/stopped — trailers and previews never send this.
            PlaybackSleepGuard.shared.set(.web, playing: (msg["playing"] as? Bool) ?? false)
        case "theme":
            // theme.js: the active colour scheme → native player, panels, window background
            ThemeStore.shared.update(from: msg)
            webView?.underPageBackgroundColor = GlassStore.shared.on ? .clear : Theme.nsBackground
        case "glass":
            // glass.js: the Transparent appearance (this Mac only) → see-through window + system blur behind it
            GlassStore.shared.update(from: msg)
            GlassStore.shared.apply(to: webView)
            evaluate("document.dispatchEvent(new CustomEvent('nimbus:glass', {detail: \(GlassStore.shared.hostInfoJSON)}));")
        case "connectServer":
            // account.js "Connect to a server": {url, hash, fingerprint?, urls?} → this Mac becomes a client of it.
            guard let address = msg["url"] as? String else { return }
            let hash = (msg["hash"] as? String) ?? ""
            let more = ((msg["urls"] as? [Any]) ?? []).compactMap { $0 as? String }
            if !AppModel.shared.connectToServer(address, hash: hash, fingerprint: (msg["fingerprint"] as? String) ?? "", more: more) {
                evaluate("document.dispatchEvent(new CustomEvent('nimbus:connect-failed'));")
            }
        case "connectCode":
            // account.js "Connect to a server" with just the 9-digit code: works from any network (server-rs/src/paircode.rs)
            guard let code = msg["code"] as? String, code.count < 40 else { return }
            Task { @MainActor in
                if let failed = await AppModel.shared.connectToServer(code: code) {
                    self.evaluate("document.dispatchEvent(new CustomEvent('nimbus:connect-failed', {detail: \(BridgeScripts.jsJSON(["error": failed]))}));")
                }
            }
        case "pairLink":
            // A pasted or scanned pairing link: nimbus://pair?u=…&c=…&f=…
            if let link = msg["link"] as? String { AppModel.shared.connectToServer(pairLink: link) }
        case "switchServer":
            AppModel.shared.leaveServer(signOut: false)
        case "signOutDevice":
            AppModel.shared.leaveServer(signOut: true)
        case "alsoServe":
            AppModel.shared.alsoServeLocally = (msg["on"] as? Bool) ?? false
        case "browseServers":
            ClientMode.shared.startBrowsing()
        case "getLoginItem", "getBackgroundMode":
            pushAlwaysOn()
        case "setLoginItem":
            // Only this Mac's own pages may change what this Mac does at login (never a server it is connected to).
            guard !RemoteAuth.isClient, let on = msg["on"] as? Bool else { return }
            AlwaysOn.shared.setLoginItem(on)
        case "setBackgroundMode":
            guard !RemoteAuth.isClient else { return }
            if let v = msg["keepSharing"] as? Bool { AlwaysOn.shared.keepSharing = v }
            if let v = msg["stayAwake"] as? Bool { AlwaysOn.shared.stayAwake = v }
            if (msg["asked"] as? Bool) == true { AlwaysOn.shared.markAsked() }
            pushAlwaysOn()
        case "getServerCore":
            pushServerCore()
        case "setServerCore":
            // Only this Mac's own pages choose which core runs this Mac's server.
            guard !RemoteAuth.isClient, let s = msg["core"] as? String, let core = ServerCore(rawValue: s) else { return }
            AppModel.shared.setServerCore(core)
        case "upscale":
            // Settings → Playback · upscaling changed: an open player follows straight away (upscale.js).
            if let s = msg["settings"] as? [String: Any] { PlayerWindowManager.shared.applyUpscale(s) }
        case "ready":
            // boot.js: the page has real content on screen → the window's launch cover can fade (MainWindowView)
            NotificationCenter.default.post(name: LaunchCover.pageReady, object: nil)
        case "log":
            NSLog("Nimbus page: %@", String(describing: msg["message"] ?? ""))
        default:
            break
        }
    }

    // MARK: calls into the page

    func evaluate(_ js: String) {
        webView?.evaluateJavaScript(js) { _, error in
            if let error { NSLog("Nimbus JS error: %@", error.localizedDescription) }
        }
    }

    /// Native player state for party.js: {pos, dur, paused, rate, buffering, ahead} or {closed: true}.
    func sendPartyState(_ s: [String: Any]) {
        evaluate("window.NimbusNativePlayer && NimbusNativePlayer.onState(\(BridgeScripts.jsJSON(s)))")
    }

    /// event: "tick" | "pause" | "ended" | "closed"
    func sendProgress(item: PlayItem, titleId: String, position: Double, duration: Double, event: String) {
        let payload: [String: Any] = [
            "id": item.id, "path": item.path, "titleId": titleId,
            "position": position.isFinite ? position : 0, "duration": duration.isFinite ? duration : 0, "event": event,
        ]
        evaluate("window.NimbusNative && window.NimbusNative.onProgress && window.NimbusNative.onProgress(\(BridgeScripts.jsJSON(payload)));")
    }

    /// You picked an audio language in the native player: the page remembers it for that show (profile prefs).
    func sendAudioChoice(showKey: String, titleId: String, lang: String) {
        let payload: [String: Any] = ["showKey": showKey, "titleId": titleId, "lang": lang]
        evaluate("window.NimbusNative && window.NimbusNative.onAudioChosen && window.NimbusNative.onAudioChosen(\(BridgeScripts.jsJSON(payload)));")
    }

    func sendClosed(titleId: String, lastItem: PlayItem?) {
        let payload: [String: Any] = ["titleId": titleId, "path": lastItem?.path ?? ""]
        evaluate("window.NimbusNative && window.NimbusNative.onClosed && window.NimbusNative.onClosed(\(BridgeScripts.jsJSON(payload)));")
    }

    func pushSettings() {
        let model = AppModel.shared
        evaluate("window.NimbusApp && (window.NimbusApp.nativePlayer = \(model.nativePlayer ? "true" : "false"), window.NimbusApp.spatialAudio = \(model.spatialAudio ? "true" : "false"));")
    }

    /// `window.NimbusApp.client` (server / connected to …), servers found on the Wi-Fi, and an event for the page.
    func pushClient() {
        evaluate("window.NimbusApp && (Object.assign(window.NimbusApp, \(BridgeScripts.jsJSON(ClientMode.shared.pageInfo))), document.dispatchEvent(new CustomEvent('nimbus:device')));")
    }

    /// `window.NimbusApp.alwaysOn` (open at login, keep sharing, stay awake) and an event for the page.
    func pushAlwaysOn() {
        evaluate("window.NimbusApp && (Object.assign(window.NimbusApp, \(BridgeScripts.jsJSON(AlwaysOn.shared.pageInfo))), document.dispatchEvent(new CustomEvent('nimbus:alwayson')));")
    }

    /// `window.NimbusApp.serverCore` ({chosen, active, rustAvailable, override?, fallback?}) and an event for the page.
    func pushServerCore() {
        evaluate("window.NimbusApp && (window.NimbusApp.serverCore = \(BridgeScripts.jsJSON(AppModel.shared.serverCoreInfo)), document.dispatchEvent(new CustomEvent('nimbus:servercore')));")
    }

    static func broadcastServerCore() {
        all = all.filter { $0.bridge != nil }
        all.forEach { $0.bridge?.pushServerCore() }
    }

    static func broadcastAlwaysOn() {
        all = all.filter { $0.bridge != nil }
        all.forEach { $0.bridge?.pushAlwaysOn() }
    }

    static func broadcastClient() {
        all = all.filter { $0.bridge != nil }
        all.forEach { $0.bridge?.pushClient() }
    }

    /// The pages allowed to drive the app and to stay inside the window: this Mac's own server, or — when connected
    /// to another server — that server's addresses only.
    /// `port` matters in client mode when the server is reached through the zero-setup tunnel (127.0.0.1:<port>),
    /// so this Mac's own server on another loopback port never counts as the connected one.
    static func isNimbusHost(_ host: String?, port: Int? = nil) -> Bool {
        guard let host, !host.isEmpty else { return false }
        return RemoteAuth.isClient ? RemoteAuth.isRemoteOrigin(host: host, port: port) : ScriptMessageProxy.isOwnServer(host, port: port)
    }

    /// Route every open Nimbus page to a hash route, e.g. "#/encoding".
    static func navigate(hash: String) {
        all = all.filter { $0.bridge != nil }
        let target = BridgeScripts.jsJSON(["hash": hash])
        all.forEach { $0.bridge?.evaluate("(function(t){ if (location.hash !== t.hash) location.hash = t.hash; })(\(target));") }
    }

    static func broadcastSettings() {
        all = all.filter { $0.bridge != nil }
        all.forEach { $0.bridge?.pushSettings() }
    }

    /// A well-formed BitTorrent magnet link (`magnet:?xt=urn:btih:…` / `urn:btmh:…`), or nil.
    static func magnetURL(_ s: String) -> URL? {
        guard s.count < 8192,
              s.range(of: "^magnet:\\?xt=urn:bt(ih|mh):[A-Za-z0-9]+(&|$)", options: [.regularExpression, .caseInsensitive]) != nil,
              let url = URL(string: s), url.scheme?.lowercased() == "magnet" else { return nil }
        return url
    }

    // MARK: WKNavigationDelegate
    // (async variants: their signatures don't depend on closure attributes that changed between SDKs)

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = navigationAction.request.url else { return .allow }
        let isMainFrame = navigationAction.targetFrame?.isMainFrame ?? true
        let local = Self.isNimbusHost(url.host, port: url.port) || ["about", "blob", "data"].contains(url.scheme ?? "")
        let scheme = url.scheme?.lowercased() ?? ""
        // Magnet links from the Nimbus page itself → default torrent app. Never from iframes, never other app schemes.
        if scheme == "magnet" {
            let fromPage = navigationAction.sourceFrame.isMainFrame
                && Self.isNimbusHost(navigationAction.sourceFrame.securityOrigin.host,
                                    port: navigationAction.sourceFrame.securityOrigin.port)
            if fromPage, let magnet = Self.magnetURL(url.absoluteString) { NSWorkspace.shared.open(magnet) }
            return .cancel
        }
        if !local && !["http", "https"].contains(scheme) { return .cancel }
        // The window itself only ever shows a Nimbus page. External links clicked in Nimbus (IMDb, TMDB…) open in
        // your normal browser; a script, form or redirect trying to take the window elsewhere is refused.
        // Iframes (trailers) load normally.
        if isMainFrame && !local {
            if navigationAction.navigationType == .linkActivated { NSWorkspace.shared.open(url) }
            return .cancel
        }
        return .allow
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        PlaybackSleepGuard.shared.set(.web, playing: false)   // a freshly loaded page isn't playing anything yet
        pushSettings()
        pushClient()
        pushAlwaysOn()
        ClientMode.shared.syncToken()
        evaluate("window.NimbusTheme && window.NimbusTheme.postNative && window.NimbusTheme.postNative();")
    }

    /// HTTPS to the connected server: its self-signed certificate must match the pinned fingerprint.
    func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = RemoteAuth.evaluate(challenge)
        completionHandler(disposition, credential)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        PlaybackSleepGuard.shared.set(.web, playing: false)
        webView.reload()
    }

    // MARK: WKUIDelegate

    /// target=_blank links → default browser
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if Self.isNimbusHost(url.host, port: url.port) { webView.load(URLRequest(url: url)) }
            else { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    /// <input type="file"> (Add films, upload subtitles…)
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo) async -> [URL]? {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        return panel.runModal() == .OK ? panel.urls : nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo) async {
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo) async -> Bool {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo) async -> String? {
        let alert = NSAlert()
        alert.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn ? field.stringValue : nil
    }
}

/// WKUserContentController keeps its handlers alive forever — this proxy avoids a retain cycle.
final class ScriptMessageProxy: NSObject, WKScriptMessageHandler {
    weak var bridge: WebBridge?
    init(_ bridge: WebBridge) { self.bridge = bridge }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        // Only the Nimbus page itself may drive the app. `window.webkit.messageHandlers` also exists inside iframes
        // (YouTube trailers), which must not be able to open players, Finder windows or URLs.
        // In client mode that page is the connected server's — and nothing else (not even localhost).
        guard message.frameInfo.isMainFrame else { return }
        let host = message.frameInfo.securityOrigin.host
        let port = message.frameInfo.securityOrigin.port
        guard RemoteAuth.isClient ? RemoteAuth.isRemoteOrigin(host: host, port: port) : Self.isOwnServer(host, port: port) else { return }
        let body = message.body
        MainActor.assumeIsolated { bridge?.handle(body) }
    }

    static func isLocal(_ host: String) -> Bool {
        host == "127.0.0.1" || host == "localhost" || host == "::1" || host == "[::1]"
    }

    /// This Mac's own Nimbus server: loopback AND the port it runs on. Any other loopback port is another app.
    /// While the port isn't known yet (the server is still starting) any loopback page counts, as before.
    static func isOwnServer(_ host: String, port: Int?) -> Bool {
        guard isLocal(host) else { return false }
        let own = ServerController.localPort
        return own == 0 || port == own
    }
}

private struct WeakBridge {
    weak var bridge: WebBridge?
    init(_ b: WebBridge) { bridge = b }
}
