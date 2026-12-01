package app.nimbus.android

import app.nimbus.android.data.Discovery
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.net.InetAddress

/** The TXT record server/remote.py registers: id, name, v, tls, fp, http (empty values when not used). */
class DiscoveryTest {
    private fun txt(vararg kv: Pair<String, String>): (String) -> String? { val m = kv.toMap(); return { k -> m[k]?.takeIf { it.isNotEmpty() } } }
    private val v4 = InetAddress.getByName("192.168.1.20")
    private val ll = InetAddress.getByName("fe80::1")

    @Test fun plainAndTls() {
        val s = Discovery.toServer("Mac", 8080, listOf(ll, v4), txt("id" to "srv1", "name" to "Albert's Mac", "tls" to "8443", "fp" to "abcd", "http" to "8080"))
        assertEquals(listOf("http://192.168.1.20:8080", "https://192.168.1.20:8443"), s.urls)
        assertEquals("Albert's Mac", s.name); assertEquals("srv1", s.id); assertNull(s.problem)
    }

    @Test fun plainOnly() {
        val s = Discovery.toServer("Mac", 8080, listOf(v4), txt("id" to "srv1", "name" to "Mac", "tls" to "", "fp" to "", "http" to "8080"))
        assertEquals(listOf("http://192.168.1.20:8080"), s.urls)
    }

    @Test fun tlsOnlyAnnouncesTheTlsPort() {
        val s = Discovery.toServer("Mac", 8443, listOf(v4), txt("id" to "srv1", "tls" to "8443", "http" to ""))
        assertEquals(listOf("https://192.168.1.20:8443"), s.urls)
    }

    @Test fun onlyLinkLocalIsAProblem() {
        val s = Discovery.toServer("Mac", 8080, listOf(ll), txt("http" to "8080"))
        assertEquals(emptyList<String>(), s.urls); assertNotNull(s.problem)
    }
}
