package app.nimbus.android.ui

import app.nimbus.android.ui.theme.Nimbus
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class GlassThemeTest {
    @After fun reset() { Nimbus.apply("nimbus", "navy") }

    @Test fun offKeepsEverythingSolid() {
        Nimbus.apply("nimbus", "navy")
        assertFalse(Nimbus.Glass)
        assertEquals(1f, Nimbus.Bg.alpha, 0.001f)
        assertEquals(1f, Nimbus.Surface.alpha, 0.001f)
    }

    @Test fun onGivesThePageTheChosenOpacityAndPanelsMore() {
        Nimbus.apply("nimbus", "black", 0.65f)
        assertTrue(Nimbus.Glass)
        assertEquals(0.65f, Nimbus.Bg.alpha, 0.01f)
        assertTrue(Nimbus.Surface.alpha > Nimbus.Bg.alpha)
        assertTrue(Nimbus.SurfaceHigh.alpha >= Nimbus.Surface.alpha)
    }

    @Test fun opacityIsClampedAndTvKeepsThePageSolid() {
        Nimbus.apply("nimbus", "navy", 0.05f)
        assertEquals(0.4f, Nimbus.Bg.alpha, 0.01f)
        Nimbus.apply("nimbus", "navy", 0.6f, pageToo = false)
        assertEquals(1f, Nimbus.Bg.alpha, 0.001f)
        assertTrue(Nimbus.Surface.alpha < 1f)
    }
}
