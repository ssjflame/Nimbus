// Keeps TMDB/fanart/subtitle API keys copied from a server (GET /api/keys), encrypted with the Keystore, for use
// by "Nimbus on this phone" when no key was typed in.

package app.nimbus.android.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * API keys (TMDB, fanart, subtitles) copied from a server whose owner lets this person's devices have them
 * (`GET /api/keys`: the owner's devices, plus artwork keys for accounts the owner explicitly approves).
 * "Nimbus on this phone" uses them for posters and descriptions when no key was typed in here.
 *
 * Kept encrypted with a key that never leaves the Android Keystore; when the Keystore can't be used the copy lives in
 * memory only and is fetched again next time (never written in plain text). A server that stops sharing (403), or a
 * sign-in it no longer accepts (401), removes its copy.
 */
object KeyVault {
    private const val ALIAS = "nimbus-shared-keys"
    private const val PREFS = "nimbus_shared_keys"
    @Volatile private var mem: Map<String, Map<String, String>>? = null       // server -> key name -> value

    /** What to do with a server's answer: keep its keys, drop our copy, or leave things as they are. */
    enum class Outcome { STORE, DROP, KEEP }

    fun outcome(status: Int, keys: Map<String, String>): Outcome = when {
        status == 200 && keys.isNotEmpty() -> Outcome.STORE
        status == 200 || status == 401 || status == 403 -> Outcome.DROP      // shares nothing / says no / signed out
        else -> Outcome.KEEP                                                  // unreachable, or an older server (404)
    }

    /** The keys in a `/api/keys` answer: non-blank strings only. */
    fun keysOf(answer: JsonObject?): Map<String, String> =
        answer?.get("keys").obj()?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim()?.takeIf { it.isNotEmpty() }?.let { k to it } }?.toMap() ?: emptyMap()

    /** First server's value for [name] ("" when nobody shared one). */
    fun pick(all: Map<String, Map<String, String>>, name: String): String = all.values.firstNotNullOfOrNull { it[name]?.takeIf { v -> v.isNotBlank() } } ?: ""

    fun get(ctx: Context, name: String): String = pick(load(ctx), name)

    @Synchronized fun settle(ctx: Context, server: String, status: Int, keys: Map<String, String>): Outcome {
        val o = outcome(status, keys)
        val all = load(ctx).toMutableMap()
        when (o) {
            Outcome.STORE -> { if (all[server] == keys) return o; all[server] = keys }
            Outcome.DROP -> { if (all.remove(server) == null) return o }
            Outcome.KEEP -> return o
        }
        mem = all; save(ctx, all)
        return o
    }

    @Synchronized private fun load(ctx: Context): Map<String, Map<String, String>> {
        mem?.let { return it }
        val out = HashMap<String, Map<String, String>>()
        try {
            val blob = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("v1", null)
            if (blob != null) {
                val raw = Base64.decode(blob, Base64.NO_WRAP)
                val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12))
                Json.parseToJsonElement(String(c.doFinal(raw, 12, raw.size - 12), Charsets.UTF_8)).obj()?.forEach { (srv, v) ->
                    v.obj()?.mapNotNull { (k, x) -> (x as? JsonPrimitive)?.content?.let { k to it } }?.toMap()?.let { out[srv] = it }
                }
            }
        } catch (e: Throwable) { }      // unreadable (restored to another phone, Keystore reset): start empty, the next sync refills it
        mem = out
        return out
    }

    private fun save(ctx: Context, all: Map<String, Map<String, String>>) {
        val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        try {
            if (all.isEmpty()) { prefs.edit().remove("v1").apply(); return }
            val json = JsonObject(all.mapValues { (_, m) -> JsonObject(m.mapValues { JsonPrimitive(it.value) }) }).toString()
            val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.ENCRYPT_MODE, key())
            prefs.edit().putString("v1", Base64.encodeToString(c.iv + c.doFinal(json.toByteArray(Charsets.UTF_8)), Base64.NO_WRAP)).apply()
        } catch (e: Throwable) {
            try { prefs.edit().remove("v1").apply() } catch (e2: Throwable) { }     // never in plain text: memory only until the Keystore works
        }
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        g.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build())
        return g.generateKey()
    }

    /** Ask [api]'s server for its keys and keep / drop our copy accordingly. Quiet: never throws. */
    suspend fun sync(ctx: Context, api: NimbusApi, server: String): Outcome = try {
        settle(ctx, server, 200, keysOf(api.sharedKeys()))
    } catch (e: ApiException) { settle(ctx, server, e.code, emptyMap()) }
    catch (e: kotlinx.coroutines.CancellationException) { throw e }
    catch (e: Exception) { Outcome.KEEP }
}
