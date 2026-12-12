package studio.glow.app

import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import java.io.File

/** Everything the app remembers about the single video it is working on. No account, no user data. */
object State {
    const val IDLE = "idle"
    const val PREPARING = "preparing"
    const val UPLOADING = "uploading"
    const val PROCESSING = "processing"
    const val DOWNLOADING = "downloading"
    const val DONE = "done"
    const val FAILED = "failed"
}

data class JobUi(
    val state: String = State.IDLE,
    val stage: String = "",
    val progress: Int = 0,
    val queue: Int = 0,
    val error: String = "",
    val savedToGallery: Boolean = false,
)

object Prefs {
    private fun sp(c: Context): SharedPreferences = c.getSharedPreferences("glow", Context.MODE_PRIVATE)

    fun jobId(c: Context): String = sp(c).getString("job_id", "") ?: ""

    fun update(c: Context, block: SharedPreferences.Editor.() -> Unit) = sp(c).edit().apply(block).apply()

    fun snapshot(c: Context): JobUi = sp(c).let {
        JobUi(
            state = it.getString("state", State.IDLE) ?: State.IDLE,
            stage = it.getString("stage", "") ?: "",
            progress = it.getInt("progress", 0),
            queue = it.getInt("queue", 0),
            error = it.getString("error", "") ?: "",
            savedToGallery = it.getBoolean("gallery", false),
        )
    }

    fun flow(c: Context): Flow<JobUi> = callbackFlow {
        val prefs = sp(c)
        val l = SharedPreferences.OnSharedPreferenceChangeListener { _, _ -> trySend(snapshot(c)) }
        prefs.registerOnSharedPreferenceChangeListener(l)
        trySend(snapshot(c))
        awaitClose { prefs.unregisterOnSharedPreferenceChangeListener(l) }
    }

    fun reset(c: Context) {
        sp(c).edit().clear().apply()
        inputFile(c).delete()
        resultFile(c).delete()
    }

    fun fail(c: Context, code: String) = update(c) { putString("state", State.FAILED); putString("error", code) }

    fun inputFile(c: Context) = File(c.filesDir, "input.mp4")
    fun resultFile(c: Context) = File(c.filesDir, "results/glow-video.mp4").also { it.parentFile?.mkdirs() }
}
