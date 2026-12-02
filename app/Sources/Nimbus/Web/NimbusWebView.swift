import SwiftUI
import WebKit

/// The Nimbus web UI, served by this Mac's server — or by the server this Mac is connected to.
struct NimbusWebView: NSViewRepresentable {
    let url: URL

    func makeCoordinator() -> WebBridge {
        WebBridge(baseURL: url)
    }

    func makeNSView(context: Context) -> WKWebView {
        let model = AppModel.shared
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []          // trailers may play with sound (no Safari autoplay block)
        config.preferences.isElementFullscreenEnabled = true
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.websiteDataStore = .default()                          // keeps your profile choice between launches

        let controller = config.userContentController
        controller.add(ScriptMessageProxy(context.coordinator), name: "nimbus")
        let version = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "1.0"
        controller.addUserScript(WKUserScript(
            source: BridgeScripts.documentStart(nativePlayer: model.nativePlayer, spatialAudio: model.spatialAudio, version: version,
                                                extra: ClientMode.shared.pageInfo),
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        controller.addUserScript(WKUserScript(source: BridgeScripts.shim, injectionTime: .atDocumentEnd, forMainFrameOnly: true))

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        webView.allowsBackForwardNavigationGestures = false
        webView.allowsMagnification = false
        webView.underPageBackgroundColor = Theme.nsBackground
        GlassStore.shared.apply(to: webView)                          // Transparent appearance (Glass.swift)
        webView.isInspectable = true                                  // Safari → Develop → Nimbus, for debugging
        webView.customUserAgent = nil
        context.coordinator.webView = webView
        EscapeGuard.webView = webView
        if RemoteAuth.isRemote(url) {
            // Another server's pages: hand over this device's saved token first (see ClientMode.prepare).
            ClientMode.shared.prepare(url) { [weak webView] in webView?.load(URLRequest(url: url)) }
        } else {
            webView.load(URLRequest(url: url))
        }
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {}

    static func dismantleNSView(_ webView: WKWebView, coordinator: WebBridge) {
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "nimbus")
    }
}
