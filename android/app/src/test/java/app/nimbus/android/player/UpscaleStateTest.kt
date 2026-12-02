package app.nimbus.android.player

import app.nimbus.android.ui.player.UpscaleState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class UpscaleStateTest {
    private val fold = UpscaleState().apply { screenW = 2316; screenH = 1080 }      // Galaxy Z Fold6 cover screen, landscape

    @Test fun lowResIsEnlargedToTheScreen() {
        assertEquals(1.5f, fold.scaleFor(1280, 720), 0.01f)
        val out = fold.outputFor(1280, 720)
        assertEquals(1920, out.width); assertEquals(1080, out.height)
    }

    @Test fun sourceThatFillsTheScreenIsLeftAlone() {
        assertTrue(fold.scaleFor(3840, 2160) < 1f)
        val out = fold.outputFor(3840, 2160)
        assertEquals(3840, out.width); assertEquals(2160, out.height)
        val near = fold.outputFor(1920, 1080)          // 1.0x: no point drawing it bigger
        assertEquals(1920, near.width)
    }

    @Test fun autoThreshold() {
        assertTrue("480p on a 1080p-tall screen is worth upscaling", fold.scaleFor(854, 480) >= 1.33f)
        assertTrue("1080p is not", fold.scaleFor(1920, 1080) < 1.33f)
    }

    @Test fun outputIsEvenAndCapped() {
        val tv = UpscaleState().apply { screenW = 7680; screenH = 4320 }
        val out = tv.outputFor(1281, 721)
        assertEquals(0, out.width % 2); assertEquals(0, out.height % 2)
        assertTrue(out.width <= 3840 && out.height <= 2160)
    }
}
