package app.nimbus.android.debug

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import fi.iki.elonen.NanoHTTPD
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

/**
 * A pretend Nimbus server on 127.0.0.1 for the debug screen tour: invented titles, generated gradient artwork.
 * Mirrors the fake used by the JVM screenshot tests, so device captures and CI renders show the same content.
 */
class FakeServer : NanoHTTPD("127.0.0.1", 0) {
    companion object {
        @Volatile private var running: FakeServer? = null
        @Synchronized fun ensure(): FakeServer = running?.takeIf { it.isAlive } ?: FakeServer().also { it.start(SOCKET_READ_TIMEOUT, true); running = it }

        val names = listOf("Glass Harbour", "The Long Orbit", "Paper Lanterns", "Northline", "Saltwater", "Quiet Engines", "Hollow Crown Road", "Ember & Ash",
            "Blue Hour", "Static Bloom", "Marrow", "The Last Ferry", "Kite Season", "Low Tide Club", "Verdigris", "Night Bus 43", "Foxglove", "Parallel Lines")

        fun title(i0: Int, show: Boolean = i0 % 3 == 0, mine: Boolean = i0 % 2 == 0): String {
            val i = Math.floorMod(i0, names.size)
            val id = if (mine) (if (show) "shows/${names[i]}" else "movies/${names[i]}") else "tmdb:${if (show) "show" else "movie"}:${100 + i}"
            val eps = if (show && mine) (1..6).joinToString(",") { e ->
                """{"id":"$id/S01E0$e.mkv","season":1,"episode":$e,"title":"Chapter $e","description":"Things get complicated when an old friend turns up with a plan.","runtime":${40 + e},"videoPath":"$id/S01E0$e.mkv","thumb":"/img/still/$i-$e"}"""
            } else ""
            val video = if (!show && mine) ""","videoPath":"$id/film.mkv"""" else ""
            return """{"id":"$id","type":"${if (show) "show" else "movie"}","tmdbId":${100 + i},"title":"${names[i]}","year":${2012 + i % 13},"description":"A small crew, one impossible job, and a city that never quite sleeps. Nothing goes to plan.","genres":["Drama","Thriller"],"poster":"/img/poster/$i","backdrop":"/img/backdrop/$i",${if (i % 2 == 1) "\"cardImage\":\"/img/clean/$i\",\"cardImageKind\":\"clean\",\"cardLogo\":\"/img/logo/$i\"," else ""}"rating":${6.1 + i % 4 * 0.7},"ageRating":"${listOf("12", "15", "PG", "18")[i % 4]}","available":$mine,"runtime":${95 + i},"released":true$video,"episodes":[$eps]}"""
        }

        fun list(r: IntRange, f: (Int) -> String = { title(it) }) = r.joinToString(",") { f(it) }
    }

    private val art = HashMap<String, ByteArray>()

    private fun png(key: String): ByteArray = synchronized(art) {
        art.getOrPut(key) {
            if (key.startsWith("/img/logo/")) {      // a title logo: white lettering on transparent, wider than tall
                val bmp = Bitmap.createBitmap(600, 200, Bitmap.Config.ARGB_8888)
                val i = key.substringAfterLast('/').toIntOrNull() ?: 0
                Canvas(bmp).drawText(names[Math.floorMod(i, names.size)].uppercase(), 300f, 130f, Paint().apply { color = 0xFFFFFFFF.toInt(); textSize = 72f; isFakeBoldText = true; textAlign = Paint.Align.CENTER; isAntiAlias = true })
                return@getOrPut ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it); bmp.recycle() }.toByteArray()
            }
            val wide = !key.contains("poster")
            val w = if (wide) 480 else 300; val h = if (wide) 270 else 450
            val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            val hues = listOf(0xFF27496D, 0xFF5C3D8A, 0xFF8A3D5C, 0xFF1F6F6B, 0xFF8A5A2B, 0xFF3D5C8A, 0xFF6B2F4A, 0xFF2F6B45).map { it.toInt() }
            val k = Math.floorMod(key.hashCode(), hues.size)
            Canvas(bmp).drawRect(0f, 0f, w.toFloat(), h.toFloat(), Paint().apply { shader = LinearGradient(0f, 0f, w.toFloat(), h.toFloat(), hues[k], hues[(k + 3) % hues.size], Shader.TileMode.CLAMP) })
            ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it); bmp.recycle() }.toByteArray()
        }
    }

    override fun serve(session: IHTTPSession): Response {
        val p = session.uri ?: ""
        if (p.startsWith("/img/") || p.startsWith("/avatars/")) {
            val bytes = png(p)
            return newFixedLengthResponse(Response.Status.OK, "image/png", ByteArrayInputStream(bytes), bytes.size.toLong())
        }
        if (session.method == Method.POST || session.method == Method.PUT) try { session.parseBody(HashMap()) } catch (e: Exception) { }
        val body = when {
            p.startsWith("/api/library") -> """{"titles":[${list(0..11) { title(it, mine = true) }}]}"""
            p.startsWith("/api/catalog/row") && !p.startsWith("/api/catalog/rows") -> {     // View more: three pages of 12
                val page = session.parms["page"]?.toIntOrNull() ?: 1
                """{"title":"Hidden Gems","page":$page,"total_pages":3,"results":[${list((page - 1) * 12 until page * 12) { title(it + 20, mine = it % 4 == 0) }}]}"""
            }
            p.startsWith("/api/recs") -> if (p.contains("exclude=") || p.contains("row=popular")) """{"items":[]}""" else """{"items":[${if (p.contains("row=trending")) list(12..17) else list(0..11)}]}"""
            p.startsWith("/api/catalog/rows") -> """{"rows":[{"key":"trending","title":"Trending Now","items":[${list(1..10)}]},{"key":"top10","title":"Top 10 Films Today","top10":true,"items":[${list(4..13)}]},{"key":"acclaimed","title":"Critically Acclaimed","items":[${list(6..15)}]},{"key":"scifi","title":"Sci-Fi & Fantasy","items":[${list(8..17)}]},{"key":"gems","title":"Hidden Gems","items":[${list(10..19)}]}]}"""
            p.startsWith("/api/catalog/search") -> """{"results":[${list(2..13)}],"people":[]}"""
            p.startsWith("/api/catalog/details") -> """{"description":"A small crew, one impossible job, and a city that never quite sleeps.","castNames":["Ada Voss","Idris Kane","Mei Tanaka","Sol Reyes","Lena Okafor","Tomas Brandt"],"directorNames":["Mara Lindqvist"],"originalLanguage":"English","runtime":118,"recommendations":[${list(5..16) { title(it, mine = false) }}],"collection":{"name":"The Orbit Collection","index":2,"total":3,"prev":${title(3, show = false, mine = false)},"next":${title(7, show = false, mine = false)}}}"""
            p.startsWith("/api/requests") -> """{"requests":[{"id":"r1","tmdbId":105,"kind":"movie","title":"Quiet Engines","year":2021,"status":"approved","poster":"/img/poster/5","by":[{"name":"Mara","me":false}]},{"id":"r2","tmdbId":109,"kind":"movie","title":"Static Bloom","year":2024,"status":"pending","poster":"/img/poster/9","by":[{"name":"Capybara","me":true}]}],"canApprove":true,"pending":1}"""
            p.startsWith("/api/avatars") -> """{"categories":[{"id":"warm","name":"Warm"},{"id":"cool","name":"Cool"}],"avatars":[]}"""
            p.startsWith("/api/profiles") -> """{"profiles":[{"id":"p1","name":"Capybara","color":3,"face":1,"kids":false,"avatar":""}]}"""
            p.startsWith("/api/sync") -> """{"cursor":"1","changes":[],"more":false,"head":"1","applied":[],"rejected":[],"superseded":[]}"""
            p.startsWith("/api/devices") -> """{"devices":[{"id":"a","name":"This phone","platform":"android","current":true},{"id":"b","name":"Jordan's MacBook Pro","platform":"mac"}]}"""
            p.startsWith("/api/ping") -> """{"id":"tour"}"""
            else -> "{}"
        }
        return newFixedLengthResponse(Response.Status.OK, "application/json", body)
    }
}
