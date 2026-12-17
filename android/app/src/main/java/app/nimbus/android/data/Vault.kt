// Encrypts stored sign-in tokens with an Android Keystore key; used by SessionStore.

package app.nimbus.android.data

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Sign-in tokens at rest: encrypted with a key that lives in the Android Keystore (it never leaves the secure
 * hardware and can't be copied off the device with the app's files). Values written before this existed are plain
 * text; [open] reads both, and callers write them back sealed the first time they load.
 * Where there is no Keystore (unit tests on a desktop JVM) values pass through unchanged.
 */
object Vault {
    private const val ALIAS = "nimbus-session-v1"
    private const val PREFIX = "ks1:"

    private fun key(): SecretKey? = try {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build()
            )
            generateKey()
        }
    } catch (t: Throwable) { null }

    fun isSealed(stored: String?): Boolean = stored?.startsWith(PREFIX) == true

    /** What to write to disk for `plain`. Falls back to the plain value when the Keystore can't be used. */
    fun seal(plain: String?): String? {
        if (plain == null || isSealed(plain)) return plain
        val k = key() ?: return plain
        return try {
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.ENCRYPT_MODE, k)
            PREFIX + Base64.getEncoder().encodeToString(c.iv + c.doFinal(plain.toByteArray(Charsets.UTF_8)))
        } catch (t: Throwable) { plain }
    }

    /** The value behind what was read from disk; null when it was sealed with a key this device no longer has
     *  (the app's data was restored onto another phone): the user signs in again. */
    fun open(stored: String?): String? {
        if (stored == null || !isSealed(stored)) return stored
        return try {
            val raw = Base64.getDecoder().decode(stored.substring(PREFIX.length))
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, key() ?: return null, GCMParameterSpec(128, raw, 0, 12))
            String(c.doFinal(raw, 12, raw.size - 12), Charsets.UTF_8)
        } catch (t: Throwable) { null }
    }
}
