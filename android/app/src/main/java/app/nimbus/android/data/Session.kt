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
) {
    val signedIn get() = !baseUrl.isNullOrEmpty() && !token.isNullOrEmpty()
}

/** One sign-in, kept until the user signs out (DataStore; the token never leaves the device). */
class SessionStore(private val ctx: Context, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(Session())
    val state: StateFlow<Session> = _state
    val current get() = _state.value

    private fun k(n: String) = stringPreferencesKey(n)

    suspend fun load() {
        val p = ctx.store.data.first()
        var dev = p[k("deviceId")]
        if (dev.isNullOrEmpty()) {
            dev = "android-" + UUID.randomUUID().toString().take(12)
            ctx.store.edit { it[k("deviceId")] = dev }
        }
        _state.value = Session(
            baseUrl = p[k("baseUrl")], token = p[k("token")], fingerprint = p[k("fingerprint")],
            serverName = p[k("serverName")], serverId = p[k("serverId")], userName = p[k("userName")], role = p[k("role")],
            profileId = p[k("profileId")], profileName = p[k("profileName")], deviceId = dev,
            profileKids = p[k("profileKids")] == "1", gridColumns = p[k("gridColumns")]?.toIntOrNull() ?: 0,
        )
    }

    fun update(f: (Session) -> Session) {
        val s = f(_state.value)
        _state.value = s
        scope.launch {
            ctx.store.edit { e ->
                fun put(n: String, v: String?) { if (v == null) e.remove(k(n)) else e[k(n)] = v }
                put("baseUrl", s.baseUrl); put("token", s.token); put("fingerprint", s.fingerprint)
                put("serverName", s.serverName); put("serverId", s.serverId); put("userName", s.userName); put("role", s.role)
                put("profileId", s.profileId); put("profileName", s.profileName); put("deviceId", s.deviceId)
                put("profileKids", if (s.profileKids) "1" else null); put("gridColumns", s.gridColumns.toString())
            }
        }
    }

    fun signOut() = update { Session(deviceId = it.deviceId, gridColumns = it.gridColumns) }
}
