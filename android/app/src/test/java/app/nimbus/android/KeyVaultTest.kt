package app.nimbus.android

import app.nimbus.android.data.KeyVault
import app.nimbus.android.data.KeyVault.Outcome
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Test

/** API keys a server shares with the owner's / chosen admins' devices: what the phone keeps and when it lets go. */
class KeyVaultTest {
    private fun j(s: String) = Json.parseToJsonElement(s) as JsonObject

    @Test fun keepsOnlyRealKeys() {
        val got = KeyVault.keysOf(j("""{"share":"owner","keys":{"tmdb_api_key":" abc ","fanart_api_key":"","os_api_key":null,"n":5,"subdl_api_key":"s"}}"""))
        assertEquals(mapOf("tmdb_api_key" to "abc", "subdl_api_key" to "s"), got)
        assertEquals(emptyMap<String, String>(), KeyVault.keysOf(j("""{"error":"no"}""")))
        assertEquals(emptyMap<String, String>(), KeyVault.keysOf(null))
    }

    @Test fun whenToKeepAndWhenToLetGo() {
        val k = mapOf("tmdb_api_key" to "abc")
        assertEquals(Outcome.STORE, KeyVault.outcome(200, k))
        assertEquals(Outcome.DROP, KeyVault.outcome(200, emptyMap()))      // the server has no keys (any more)
        assertEquals(Outcome.DROP, KeyVault.outcome(403, emptyMap()))      // sharing turned off, or no longer owner / admin
        assertEquals(Outcome.DROP, KeyVault.outcome(401, emptyMap()))      // this device was signed out
        assertEquals(Outcome.KEEP, KeyVault.outcome(404, emptyMap()))      // an older server: says nothing either way
        assertEquals(Outcome.KEEP, KeyVault.outcome(-1, emptyMap()))       // unreachable
        assertEquals(Outcome.KEEP, KeyVault.outcome(500, emptyMap()))
    }

    @Test fun firstServerThatHasTheKeyWins() {
        val all = linkedMapOf("a" to mapOf("fanart_api_key" to "f"), "b" to mapOf("tmdb_api_key" to "t", "fanart_api_key" to "f2"))
        assertEquals("t", KeyVault.pick(all, "tmdb_api_key"))
        assertEquals("f", KeyVault.pick(all, "fanart_api_key"))
        assertEquals("", KeyVault.pick(all, "os_api_key"))
        assertEquals("", KeyVault.pick(emptyMap(), "tmdb_api_key"))
    }
}
