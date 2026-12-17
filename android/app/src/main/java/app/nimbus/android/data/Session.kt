// The signed-in state (server address, token, profile, synced prefs) and its DataStore-backed SessionStore.

package app.nimbus.android.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.util.UUID

private val Context.store by preferencesDataStore("session")

data class Session(
    val baseUrl: String? = null, val token: String? = null, val fingerprint: String? = null,
    val serverName: String? = null, val serverId: String? = null, val userName: String? = null, val role: String? = null,
    val profileId: String? = null, val profileName: String? = null, val deviceId: String = "",
    val profileKids: Boolean = false, val gridColumns: Int = 0,   // 0 = automatic (3 on phones)
    val profileAvatar: String? = null,
    val urls: List<String> = emptyList(),          // every address of the server (home Wi-Fi, internet, Tailscale): the app uses whichever answers
    val prefs: Map<String, String> = emptyMap(),   // appearance + advanced settings, e.g. accent, bar, gridCard, subSize
    val p2pId: String? = null, val p2pRelay: String? = null,   // zero-setup tunnel (iroh): used when no address answers
    val secure: Boolean = false,                   // the server has answered over pinned https: plain http on a network is never used for it again
) {
    fun pref(key: String, default: String): String = prefs[key] ?: default
    fun flag(key: String, default: Boolean): Boolean = prefs[key]?.let { it == "1" } ?: default
    /** "Nimbus on this phone": the app is its own library (LocalServer on 127.0.0.1) instead of talking to another device. */
    val standalone get() = serverId?.startsWith("local-") == true
    val signedIn get() = !baseUrl.isNullOrEmpty() && !token.isNullOrEmpty()
}

/** One sign-in, kept until the user signs out (DataStore; the token never leaves the device). */
/** `ephemeral`: nothing is read from or written to disk (the debug screen tour runs in its own process with a throw-away session). */
class SessionStore(private val ctx: Context, private val scope: CoroutineScope, private val ephemeral: Boolean = false) {
    private val _state = MutableStateFlow(Session())
    val state: StateFlow<Session> = _state
    val current get() = _state.value

    private fun k(n: String) = stringPreferencesKey(n)

    suspend fun load() {
        if (ephemeral) { if (_state.value.deviceId.isEmpty()) _state.value = _state.value.copy(deviceId = "tour-device"); return }
        val p = ctx.store.data.first()
        var dev = p[k("deviceId")]
        if (dev.isNullOrEmpty()) {
            dev = "android-" + UUID.randomUUID().toString().take(12)
            ctx.store.edit { it[k("deviceId")] = dev }
        }
        val storedToken = p[k("token")]
        // tokens from before they were encrypted at rest: sealed with the Keystore key right away
        if (storedToken != null && !Vault.isSealed(storedToken)) Vault.seal(storedToken)?.let { sealed -> if (sealed != storedToken) ctx.store.edit { it[k("token")] = sealed } }
        _state.value = Session(
            baseUrl = p[k("baseUrl")], token = Vault.open(storedToken), fingerprint = p[k("fingerprint")],
            serverName = p[k("serverName")], serverId = p[k("serverId")], userName = p[k("userName")], role = p[k("role")],
            profileId = p[k("profileId")], profileName = p[k("profileName")], deviceId = dev,
            profileKids = p[k("profileKids")] == "1", gridColumns = p[k("gridColumns")]?.toIntOrNull() ?: 0,
            profileAvatar = p[k("profileAvatar")],
            urls = (p[k("urls")] ?: "").split('\n').filter { it.startsWith("http") },
            p2pId = p[k("p2pId")], p2pRelay = p[k("p2pRelay")], secure = p[k("secure")] == "1",
            prefs = (p[k("prefs")] ?: "").split('\n').mapNotNull { l -> l.indexOf('=').takeIf { it > 0 }?.let { l.substring(0, it) to l.substring(it + 1) } }.toMap(),
        )
    }

    fun update(f: (Session) -> Session) {
        val s = f(_state.value)
        _state.value = s
        if (ephemeral) return
        scope.launch {
            ctx.store.edit { e ->
                fun put(n: String, v: String?) { if (v == null) e.remove(k(n)) else e[k(n)] = v }
                put("baseUrl", s.baseUrl); put("token", Vault.seal(s.token)); put("fingerprint", s.fingerprint)
                put("serverName", s.serverName); put("serverId", s.serverId); put("userName", s.userName); put("role", s.role)
                put("profileId", s.profileId); put("profileName", s.profileName); put("deviceId", s.deviceId)
                put("profileKids", if (s.profileKids) "1" else null); put("gridColumns", s.gridColumns.toString())
                put("profileAvatar", s.profileAvatar)
                put("urls", s.urls.joinToString("\n").ifEmpty { null })
                put("p2pId", s.p2pId); put("p2pRelay", s.p2pRelay); put("secure", if (s.secure) "1" else null)
                put("prefs", s.prefs.entries.joinToString("\n") { it.key + "=" + it.value.replace("\n", " ") })
            }
        }
    }

    fun signOut() = update { Session(deviceId = it.deviceId, gridColumns = it.gridColumns, prefs = it.prefs) }
    fun setPref(key: String, value: String) = update { it.copy(prefs = it.prefs + (key to value)) }
    fun resetPrefs() = update { it.copy(prefs = emptyMap(), gridColumns = 0) }
}
