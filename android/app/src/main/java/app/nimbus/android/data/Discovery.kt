// Finds Nimbus servers on the local network (mDNS/NSD) for the Connect screen in onboarding.

package app.nimbus.android.data

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.util.Log
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress

/** `problem`: found on the network, but with no address this phone can use (said in plain words on the Connect screen). */
data class FoundServer(val name: String, val urls: List<String>, val id: String?, val fingerprintPrefix: String?, val problem: String? = null) {
    val key: String get() = id ?: name
}

/** Finds Nimbus servers on the Wi-Fi (`_nimbus._tcp`, announced by the Mac app / server). */
object Discovery {
    private const val TYPE = "_nimbus._tcp."
    const val TAG = "NimbusDiscovery"      // logged at warning level on purpose, so pairing problems show up in bug reports

    /**
     * What the server's announcement turns into. Pure, so it is unit-tested with the exact TXT record the server registers
     * (`id`, `name`, `v`, `tls`, `fp`, `http`): plain http on the LAN port first, then https; IPv4 before IPv6;
     * link-local IPv6 (fe80::…) is left out because an address like that only works together with a network interface name.
     */
    fun toServer(serviceName: String?, port: Int, addresses: List<InetAddress>, txt: (String) -> String?): FoundServer {
        val name = txt("name") ?: serviceName ?: "Nimbus"
        val v4 = addresses.filterIsInstance<Inet4Address>().filter { !it.isLoopbackAddress }.mapNotNull { it.hostAddress }
        val v6 = addresses.filterIsInstance<Inet6Address>().filter { !it.isLoopbackAddress && !it.isLinkLocalAddress }.mapNotNull { it.hostAddress }.map { "[" + it.substringBefore('%') + "]" }
        val hosts = (v4 + v6).distinct()
        val tls = txt("tls")?.toIntOrNull()?.takeIf { it > 0 }
        // `http` is empty when the server only listens with https; then the announced port is the https one
        val http = txt("http")?.toIntOrNull()?.takeIf { it > 0 } ?: port.takeIf { it > 0 && it != tls && txt("http") == null }
        val urls = ArrayList<String>()
        for (h in hosts) { if (http != null) urls.add("http://$h:$http") }
        for (h in hosts) { if (tls != null) urls.add("https://$h:$tls") }
        val problem = when {
            hosts.isEmpty() -> "$name was found, but only with an address this phone can't use. Type its address instead (on the server: Settings → People & devices → Remote access shows it)."
            urls.isEmpty() -> "$name was found, but it didn't say which port to use. Update Nimbus on the server."
            else -> null
        }
        return FoundServer(name, urls, txt("id"), txt("fp"), problem)
    }

    fun servers(ctx: Context): Flow<List<FoundServer>> = callbackFlow {
        val nsd = ctx.applicationContext.getSystemService(Context.NSD_SERVICE) as? NsdManager
        if (nsd == null) { trySend(emptyList()); awaitClose { }; return@callbackFlow }
        val wifi = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        val lock = try { wifi?.createMulticastLock("nimbus-discovery")?.apply { setReferenceCounted(false); acquire() } } catch (e: Exception) { null }
        val found = LinkedHashMap<String, FoundServer>()
        val callbacks = ArrayList<Any>()

        fun txt(info: NsdServiceInfo, key: String): String? =
            try { info.attributes[key]?.let { String(it, Charsets.UTF_8) }?.takeIf { it.isNotEmpty() } } catch (e: Exception) { null }

        fun publish(info: NsdServiceInfo, addresses: List<InetAddress>) {
            val s = toServer(info.serviceName, info.port, addresses) { txt(info, it) }
            Log.w(TAG, "resolved '${info.serviceName}' port=${info.port} addresses=${addresses.map { it.hostAddress }} txt=${info.attributes.keys} -> urls=${s.urls} problem=${s.problem != null}")
            synchronized(found) { found[info.serviceName ?: s.key] = s }
            trySend(synchronized(found) { found.values.toList() })
        }

        // Android 14+: one callback per service gives every address (IPv4 and IPv6) and keeps them up to date.
        fun watch(service: NsdServiceInfo) {
            if (Build.VERSION.SDK_INT >= 34) {
                val cb = object : NsdManager.ServiceInfoCallback {
                    override fun onServiceInfoCallbackRegistrationFailed(errorCode: Int) { Log.w(TAG, "could not look up '${service.serviceName}' (error $errorCode)") }
                    override fun onServiceUpdated(info: NsdServiceInfo) { publish(info, info.hostAddresses) }
                    override fun onServiceLost() { }
                    override fun onServiceInfoCallbackUnregistered() { }
                }
                try { nsd.registerServiceInfoCallback(service, { it.run() }, cb); synchronized(callbacks) { callbacks.add(cb) } }
                catch (e: Exception) { Log.w(TAG, "lookup of '${service.serviceName}' failed: ${e.message}") }
                return
            }
            legacyResolve(nsd, service, 0) { info -> publish(info, listOfNotNull(@Suppress("DEPRECATION") info.host)) }
        }

        val listener = object : NsdManager.DiscoveryListener {
            override fun onStartDiscoveryFailed(serviceType: String?, errorCode: Int) { Log.w(TAG, "discovery could not start (error $errorCode)") }
            override fun onStopDiscoveryFailed(serviceType: String?, errorCode: Int) {}
            override fun onDiscoveryStarted(serviceType: String?) { Log.w(TAG, "looking for $TYPE on this network") }
            override fun onDiscoveryStopped(serviceType: String?) {}
            override fun onServiceFound(service: NsdServiceInfo) { Log.w(TAG, "found '${service.serviceName}'"); watch(service) }
            override fun onServiceLost(service: NsdServiceInfo) {
                Log.w(TAG, "lost '${service.serviceName}'")
                val gone = synchronized(found) { found.remove(service.serviceName) != null }
                if (gone) trySend(synchronized(found) { found.values.toList() })
            }
        }
        try { nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, listener) } catch (e: Exception) { Log.w(TAG, "discovery failed: ${e.message}") }
        awaitClose {
            try { nsd.stopServiceDiscovery(listener) } catch (e: Exception) { }
            if (Build.VERSION.SDK_INT >= 34) synchronized(callbacks) { callbacks.forEach { try { nsd.unregisterServiceInfoCallback(it as NsdManager.ServiceInfoCallback) } catch (e: Exception) { } } }
            try { lock?.release() } catch (e: Exception) { }
        }
    }

    /** Before Android 14 only one lookup may run at a time; a busy answer is retried a few times. */
    @Suppress("DEPRECATION")
    private fun legacyResolve(nsd: NsdManager, service: NsdServiceInfo, attempt: Int, done: (NsdServiceInfo) -> Unit) {
        try {
            nsd.resolveService(service, object : NsdManager.ResolveListener {
                override fun onResolveFailed(s: NsdServiceInfo?, errorCode: Int) {
                    Log.w(TAG, "lookup of '${service.serviceName}' failed (error $errorCode, try ${attempt + 1})")
                    if (attempt < 4) android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({ legacyResolve(nsd, service, attempt + 1, done) }, 600L * (attempt + 1))
                }
                override fun onServiceResolved(info: NsdServiceInfo) = done(info)
            })
        } catch (e: Exception) { Log.w(TAG, "lookup of '${service.serviceName}' failed: ${e.message}") }
    }
}
