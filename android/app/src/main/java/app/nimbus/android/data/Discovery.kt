package app.nimbus.android.data

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow

data class FoundServer(val name: String, val urls: List<String>, val id: String?, val fingerprintPrefix: String?)

/** Finds Nimbus servers on the Wi-Fi (`_nimbus._tcp`, announced by the Mac app / server). */
object Discovery {
    private const val TYPE = "_nimbus._tcp."

    fun servers(ctx: Context): Flow<List<FoundServer>> = callbackFlow {
        val nsd = ctx.applicationContext.getSystemService(Context.NSD_SERVICE) as? NsdManager
        if (nsd == null) { trySend(emptyList()); awaitClose { }; return@callbackFlow }
        val wifi = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        val lock = try { wifi?.createMulticastLock("nimbus-discovery")?.apply { setReferenceCounted(false); acquire() } } catch (e: Exception) { null }
        val found = LinkedHashMap<String, FoundServer>()

        fun txt(info: NsdServiceInfo, key: String): String? =
            try { info.attributes[key]?.let { String(it, Charsets.UTF_8) }?.takeIf { it.isNotEmpty() } } catch (e: Exception) { null }

        @Suppress("DEPRECATION")
        fun resolve(service: NsdServiceInfo) {
            try {
                nsd.resolveService(service, object : NsdManager.ResolveListener {
                    override fun onResolveFailed(s: NsdServiceInfo?, errorCode: Int) {}
                    override fun onServiceResolved(info: NsdServiceInfo) {
                        val host = info.host?.hostAddress ?: return
                        val h = if (host.contains(':')) "[${host.substringBefore('%')}]" else host
                        val urls = ArrayList<String>()
                        val http = txt(info, "http")?.toIntOrNull() ?: info.port
                        if (http > 0) urls.add("http://$h:$http")
                        txt(info, "tls")?.toIntOrNull()?.takeIf { it > 0 }?.let { urls.add("https://$h:$it") }
                        if (urls.isEmpty()) return
                        val name = txt(info, "name") ?: info.serviceName ?: "Nimbus"
                        found[info.serviceName ?: h] = FoundServer(name, urls, txt(info, "id"), txt(info, "fp"))
                        trySend(found.values.toList())
                    }
                })
            } catch (e: Exception) { /* already resolving: the next announcement will retry */ }
        }

        val listener = object : NsdManager.DiscoveryListener {
            override fun onStartDiscoveryFailed(serviceType: String?, errorCode: Int) {}
            override fun onStopDiscoveryFailed(serviceType: String?, errorCode: Int) {}
            override fun onDiscoveryStarted(serviceType: String?) {}
            override fun onDiscoveryStopped(serviceType: String?) {}
            override fun onServiceFound(service: NsdServiceInfo) = resolve(service)
            override fun onServiceLost(service: NsdServiceInfo) {
                if (found.remove(service.serviceName) != null) trySend(found.values.toList())
            }
        }
        try { nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, listener) } catch (e: Exception) { }
        awaitClose {
            try { nsd.stopServiceDiscovery(listener) } catch (e: Exception) { }
            try { lock?.release() } catch (e: Exception) { }
        }
    }
}
