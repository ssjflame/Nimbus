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
    /// Called (debounced) after the drawable size settles, e.g. at the end of a live resize or a full-screen switch.
    var onSizeSettled: (() -> Void)?
    private var settleWork: DispatchWorkItem?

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

    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        updateDrawable()
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        updateDrawable()
    }

    /// Keep the drawable exactly the view's size in pixels. Implicit Core Animation actions are disabled,
    /// otherwise every frame change animates over 0.25 s and the video wobbles/stretches while resizing
    /// or entering full screen.
    private func updateDrawable() {
        guard bounds.width >= 2, bounds.height >= 2 else { return }
        let scale = window?.backingScaleFactor ?? NSScreen.main?.backingScaleFactor ?? 2
        let pixels = CGSize(width: (bounds.width * scale).rounded(), height: (bounds.height * scale).rounded())
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        if metalLayer.contentsScale != scale { metalLayer.contentsScale = scale }
        if metalLayer.frame != bounds { metalLayer.frame = bounds }
        let changed = metalLayer.drawableSize != pixels
        if changed { metalLayer.drawableSize = pixels }
        CATransaction.commit()
        if changed { scheduleSettled() }
    }

    override func viewDidEndLiveResize() {
        super.viewDidEndLiveResize()
        scheduleSettled()
    }

    private func scheduleSettled() {
        settleWork?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.onSizeSettled?() }
        settleWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12, execute: work)
    }
}

/// SwiftUI wrapper; hands the layer to the player model once the view exists.
struct MPVVideoView: NSViewRepresentable {
    let model: PlayerModel

    func makeNSView(context: Context) -> MPVMetalView {
        let view = MPVMetalView(frame: NSRect(x: 0, y: 0, width: 1280, height: 720))
        view.autoresizingMask = [.width, .height]
        view.onSizeSettled = { [weak model] in model?.videoResized() }
        model.attach(layer: view.metalLayer)
        return view
    }

    func updateNSView(_ nsView: MPVMetalView, context: Context) {}
}
