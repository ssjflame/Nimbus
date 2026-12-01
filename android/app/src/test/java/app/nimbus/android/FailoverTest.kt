package app.nimbus.android

import app.nimbus.android.data.Failover
import app.nimbus.android.data.PairLink
import app.nimbus.android.data.SavedServer
import app.nimbus.android.data.Session
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Which address the app tries when (home Wi-Fi, internet, Tailscale, then the zero-setup tunnel). */
class FailoverTest {
    private val lan = "http://192.168.1.20:8080"
    private val pub = "https://203.0.113.7:8443"
    private val ts = "http://mac.tail1234.ts.net:8080"
    private val tunnel = "http://127.0.0.1:41234"
    private val id = "f".repeat(52)

    @Test fun currentAddressFirstThenTheServersOrder() {
        assertEquals(listOf(pub, lan, ts), Failover.order(pub, listOf(lan, pub, ts), id))
    }

    @Test fun onTheTunnelTheRealAddressesComeFirst() {
        // back home: the home network must win over the tunnel that still works
        assertEquals(listOf(lan, pub, ts), Failover.order(tunnel, listOf(lan, tunnel, pub, ts), id))
    }

    @Test fun withoutATunnelIdLoopbackIsARealServer() {
        // tests and the emulator talk to a server on 127.0.0.1: never skipped or dropped
        assertEquals(listOf(tunnel, lan), Failover.order(tunnel, listOf(lan), null))
        assertEquals(listOf(tunnel, lan), Failover.keep(listOf(tunnel, lan), null))
    }

    @Test fun tunnelAddressIsNeverKept() {
        assertEquals(listOf(lan, pub), Failover.keep(listOf(tunnel, lan, pub, lan, "http://localhost:9"), id))
        assertTrue(Failover.isTunnel(tunnel)); assertFalse(Failover.isTunnel(lan)); assertFalse(Failover.isTunnel(null))
    }

    @Test fun ids() {
        assertEquals(id, Failover.cleanId(" ${id.uppercase()} "))
        assertNull(Failover.cleanId("short")); assertNull(Failover.cleanId("has space in it 0123456789")); assertNull(Failover.cleanId(null))
    }

    @Test fun describesTheConnection() {
        assertEquals("From anywhere · via a Nimbus relay", Failover.describe(tunnel, null, "relay", id))
        assertEquals("From anywhere · direct", Failover.describe(tunnel, "ab", "direct", id))
        assertEquals("From anywhere · connecting", Failover.describe(tunnel, null, null, id))
        assertEquals("Encrypted", Failover.describe(pub, "ab", null, id))
        assertEquals("Home network", Failover.describe(lan, null, null, id))
        // a server on this machine (tests, emulator) without a tunnel id is just the home network
        assertEquals("Home network", Failover.describe(tunnel, null, null, null))
    }

    @Test fun pairingLinkCarriesTheTunnelId() {
        val l = PairLink.parse("nimbus://pair?u=$lan&c=482913&s=srv1&f=&n=$id")!!
        assertEquals(id, l.p2pId)
        // an id alone (no address that fits the QR code) is still a link you can use
        assertEquals(id, PairLink.parse("nimbus://pair?u=&c=482913&s=srv1&n=$id")!!.p2pId)
        assertNull(PairLink.parse("nimbus://pair?u=$lan&c=482913&n=bad!")!!.p2pId)
    }

    @Test fun savedServerKeepsTheIdAndARealAddress() {
        val s = Session(baseUrl = tunnel, token = "t", serverId = "srv1", urls = listOf(lan, pub), p2pId = id, p2pRelay = "https://relay.example/")
        val saved = SavedServer.of(s, null, null)!!
        assertEquals(lan, saved.baseUrl)
        val back = SavedServer.from(saved.toJson())!!
        assertEquals(id, back.p2pId); assertEquals("https://relay.example/", back.p2pRelay)
        assertEquals(id, back.toSession(Session(deviceId = "d")).p2pId)
    }
}
