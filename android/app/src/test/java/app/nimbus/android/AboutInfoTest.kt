package app.nimbus.android

import app.nimbus.android.data.AboutInfo
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AboutInfoTest {
    private fun st(release: String?, core: String?) = buildJsonObject { put("version", 12); if (release != null) put("release", release); if (core != null) put("server", core) }

    @Test fun rustServerSameRelease() {
        val l = AboutInfo.describe("0.2.4", false, "Living room Mac", st("0.2.4", "rust"), standalone = false)
        assertEquals("Nimbus 0.2.4 (Android)", l.app)
        assertEquals("Living room Mac · Nimbus 0.2.4 · Rust core", l.server)
        assertNull(l.hint)
    }

    @Test fun olderServerGetsAHint() {
        val l = AboutInfo.describe("0.3.0", true, "Mac", st("0.2.4", "python"), standalone = false)
        assertEquals("Nimbus 0.3.0 (Android TV)", l.app)
        assertEquals("Mac · Nimbus 0.2.4 · Python core", l.server)
        assertEquals("Server is older — some features need an update.", l.hint)
    }

    @Test fun serverFromBeforeTheFieldCountsAsOlder() {
        val l = AboutInfo.describe("0.2.5", false, "Mac", st(null, null), standalone = false)
        assertEquals("Mac · an older Nimbus · Python core", l.server)
        assertEquals("Server is older — some features need an update.", l.hint)
    }

    @Test fun newerServerAndCloseVersions() {
        assertEquals("This app is older than the server — update it to get everything.", AboutInfo.describe("0.2.1", false, "Mac", st("0.2.4", "rust"), false).hint)
        assertNull(AboutInfo.describe("0.2.3", false, "Mac", st("0.2.4", "rust"), false).hint)
        assertNull(AboutInfo.describe("0.2.4", false, "Mac", st("dev", "rust"), false).hint)
        assertNull(AboutInfo.describe("0.2.0-dev", false, "Mac", st(null, null), false).hint)
    }

    @Test fun standalonePhoneShowsOnlyTheApp() {
        val l = AboutInfo.describe("0.2.4", false, null, null, standalone = true)
        assertNull(l.server); assertNull(l.hint)
    }
}
