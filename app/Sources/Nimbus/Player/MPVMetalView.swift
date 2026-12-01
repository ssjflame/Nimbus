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
///
/// Fit centring, worked through (16:10 window 1440 × 900 pt, 2.39:1 film, controls hidden or shown):
///  - The view fills the player area exactly; AppKit owns the layer's frame (layer-BACKED via `makeBackingLayer`,
///    so the layer always sits where the view is — the old code forced `layer.frame = bounds`, i.e. origin 0,0 in
///    the superlayer, which could shift the picture under the title strip and make one bar look bigger).
///  - drawable = bounds × scale = 2880 × 1800 px; mpv letterboxes inside it with video-align-y = 0 and all
///    video-margin-ratio-* = 0: picture height = 2880 / 2.39 = 1205 px, bars = (1800 − 1205) / 2 = 297.5 px top
///    AND bottom (osd-dimensions/mt = mb in the ⌥⌘D HUD).
///  - The SwiftUI controls are an overlay in a ZStack: they never change this view's size, so showing them doesn't
///    move the picture.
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
        // The drawable always matches the bounds, so gravity only matters for the odd frame while a resize is in
        // flight: resizeAspect keeps even that one centred instead of stretched.
        metalLayer.contentsGravity = .resizeAspect
        wantsLayer = true           // layer-backed: AppKit asks makeBackingLayer() and keeps the frame in sync
        layerContentsRedrawPolicy = .never      // mpv draws; AppKit must never try to
    }

    override func makeBackingLayer() -> CALayer { metalLayer }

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
        let changed = metalLayer.drawableSize != pixels
        if changed { metalLayer.drawableSize = pixels }
        CATransaction.commit()
        if changed { scheduleSettled() }
    }

    /// ⌥⌘D HUD: where the video view / layer really are, to check Fit centring on a real Mac.
    var geometryDescription: String {
        let inWindow = convert(bounds, to: nil)
        let win = window?.contentView?.bounds.size ?? .zero
        return String(format: "video view: %.0f×%.0f at y %.0f (window %.0f×%.0f)  layer: %.0f×%.0f at %.0f,%.0f  drawable: %.0f×%.0f",
                      bounds.width, bounds.height, inWindow.minY, win.width, win.height,
                      metalLayer.frame.width, metalLayer.frame.height, metalLayer.frame.minX, metalLayer.frame.minY,
                      metalLayer.drawableSize.width, metalLayer.drawableSize.height)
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
        model.videoView = view
        model.attach(layer: view.metalLayer)
        return view
    }

    func updateNSView(_ nsView: MPVMetalView, context: Context) {}

    static func dismantleNSView(_ nsView: MPVMetalView, coordinator: ()) {
        nsView.onSizeSettled = nil
    }
}
