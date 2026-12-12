package studio.glow.app

import android.content.Context
import android.net.Uri
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL

/** Raised for failures the doctor can act on; [code] maps to an err_* string. */
class ApiError(val code: String) : IOException(code)

data class JobStatus(val state: String, val stage: String, val progress: Int, val queue: Int, val errorCode: String?)

/** Tiny HTTP client for the Glow server. Anonymous: the job id returned by the server is the only credential. */
object GlowApi {
    private val base get() = BuildConfig.SERVER_URL.trimEnd('/')

    private fun open(path: String, method: String): HttpURLConnection {
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.requestMethod = method
        c.connectTimeout = 20_000
        c.readTimeout = 60_000
        if (BuildConfig.APP_KEY.isNotEmpty()) c.setRequestProperty("X-Glow-Key", BuildConfig.APP_KEY)
        return c
    }

    private fun mapHttp(code: Int): String = when (code) {
        413 -> "too_large"
        429 -> "rate_limited"
        503 -> "busy"
        404 -> "expired"
        else -> "server"
    }

    /** Streams the local video file to the server and returns the new job id. */
    fun upload(file: File, onProgress: (Int) -> Unit): String {
        val c = open("/v1/jobs", "POST")
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/octet-stream")
        c.setFixedLengthStreamingMode(file.length())
        var last = -1
        try {
            c.outputStream.use { out ->
                file.inputStream().use { input ->
                    val buf = ByteArray(64 * 1024)
                    var sent = 0L
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        sent += n
                        val pct = (sent * 100 / file.length()).toInt()
                        if (pct != last) { last = pct; onProgress(pct) }
                    }
                }
            }
            val code = c.responseCode
            if (code != 201) throw ApiError(mapHttp(code))
            return JSONObject(c.inputStream.bufferedReader().readText()).getString("id")
        } finally {
            c.disconnect()
        }
    }

    fun status(id: String): JobStatus {
        val c = open("/v1/jobs/$id", "GET")
        try {
            val code = c.responseCode
            if (code == 404) return JobStatus("gone", "", 0, 0, null)
            if (code != 200) throw IOException("status $code")
            val j = JSONObject(c.inputStream.bufferedReader().readText())
            return JobStatus(
                state = j.getString("state"),
                stage = j.optString("stage"),
                progress = j.optInt("progress"),
                queue = j.optInt("queue_position"),
                errorCode = if (j.isNull("error_code")) null else j.optString("error_code"),
            )
        } finally {
            c.disconnect()
        }
    }

    fun download(id: String, dest: File, onProgress: (Int) -> Unit) {
        val c = open("/v1/jobs/$id/video", "GET")
        c.readTimeout = 120_000
        try {
            if (c.responseCode != 200) throw ApiError(mapHttp(c.responseCode))
            val total = c.contentLengthLong
            val tmp = File(dest.parentFile, dest.name + ".part")
            c.inputStream.use { input -> tmp.outputStream().use { copy(input, it, total, onProgress) } }
            if (!tmp.renameTo(dest)) throw IOException("rename failed")
        } finally {
            c.disconnect()
        }
    }

    /** Best effort: free the server copy as soon as we have the video (the server also auto-deletes after 48 h). */
    fun delete(id: String) {
        try {
            val c = open("/v1/jobs/$id", "DELETE")
            c.responseCode
            c.disconnect()
        } catch (_: Exception) {
        }
    }

    private fun copy(input: InputStream, out: OutputStream, total: Long, onProgress: (Int) -> Unit) {
        val buf = ByteArray(64 * 1024)
        var done = 0L
        var last = -1
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            out.write(buf, 0, n)
            done += n
            if (total > 0) {
                val pct = (done * 100 / total).toInt()
                if (pct != last) { last = pct; onProgress(pct) }
            }
        }
    }

    /** Copies the picked content:// video into app storage so the upload does not depend on the picker's temporary grant. */
    fun importVideo(ctx: Context, uri: Uri, dest: File) {
        ctx.contentResolver.openInputStream(uri)?.use { input -> dest.outputStream().use { input.copyTo(it, 256 * 1024) } }
            ?: throw IOException("cannot open $uri")
    }
}
