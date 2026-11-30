import AppKit
import QuartzCore
import SwiftUI

/// CAMetalLayer that ignores the bogus 1×1 drawable sizes MoltenVK sometimes sets during window changes.
final class MPVMetalLayer: CAMetalLayer {
    override var drawableSize: CGSize {
        get { super.drawableSize }
        set {
            if newValue.width > 1 && newValue.height > 1 { super.drawableSize = newValue }
        }
    }
}

/// NSView backed by the Metal layer mpv draws into.
final class MPVMetalView: NSView {
    let metalLayer = MPVMetalLayer()

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        metalLayer.backgroundColor = NSColor.black.cgColor
        metalLayer.framebufferOnly = true
        metalLayer.wantsExtendedDynamicRangeContent = true   // lets HDR highlights use the XDR display's headroom
        metalLayer.contentsGravity = .resizeAspect
        metalLayer.autoresizingMask = [.layerWidthSizable, .layerHeightSizable]
        layer = metalLayer          // layer-hosting view: set the layer first, then wantsLayer
        wantsLayer = true
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override var isOpaque: Bool { true }

    override func viewDidChangeBackingProperties() {
        super.viewDidChangeBackingProperties()
        updateDrawable()
    }

    override func layout() {
        super.layout()
        updateDrawable()
    }

    private func updateDrawable() {
        let scale = window?.backingScaleFactor ?? NSScreen.main?.backingScaleFactor ?? 2
        metalLayer.contentsScale = scale
        metalLayer.frame = bounds
        metalLayer.drawableSize = CGSize(width: bounds.width * scale, height: bounds.height * scale)
    }
}

/// SwiftUI wrapper; hands the layer to the player model once the view exists.
struct MPVVideoView: NSViewRepresentable {
    let model: PlayerModel

    func makeNSView(context: Context) -> MPVMetalView {
        let view = MPVMetalView(frame: NSRect(x: 0, y: 0, width: 1280, height: 720))
        model.attach(layer: view.metalLayer)
        return view
    }

    func updateNSView(_ nsView: MPVMetalView, context: Context) {}
}
