package studio.glow.app

import android.app.NotificationManager
import android.content.ContentValues
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.work.CoroutineWorker
import androidx.work.ForegroundInfo
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.CancellationException

/**
 * The whole client-side job, with zero interaction: send the video -> poll -> download -> save to the gallery -> notify.
 * State lives in [Prefs], so the screen (or the whole process) can come and go while this keeps running.
 */
class GlowWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {

    override suspend fun getForegroundInfo(): ForegroundInfo = info(applicationContext.getString(R.string.notif_working), 0)

    private fun info(text: String, pct: Int): ForegroundInfo {
        val n = Notifs.progress(applicationContext, text, pct)
        return if (Build.VERSION.SDK_INT >= 29) ForegroundInfo(Notifs.ID_PROGRESS, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        else ForegroundInfo(Notifs.ID_PROGRESS, n)
    }

    private suspend fun foreground(text: String, pct: Int) {
        try { setForeground(info(text, pct)) } catch (_: Exception) { /* not allowed from background on some devices: keep working anyway */ }
    }

    private fun stageText(stage: String): Int = when (stage) {
        "checking" -> R.string.stage_checking
        "listening" -> R.string.stage_listening
        "planning" -> R.string.stage_planning
        "designing" -> R.string.stage_designing
        "finishing" -> R.string.stage_finishing
        else -> R.string.queued
    }

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val c = applicationContext
        foreground(c.getString(R.string.notif_working), 0)
        try {
            var id = Prefs.jobId(c)

            // 1) upload (only if this job has not been created on the server yet)
            if (id.isEmpty()) {
                val input = Prefs.inputFile(c)
                if (!input.exists()) { Prefs.fail(c, "unreadable_video"); return@withContext Result.failure() }
                Prefs.update(c) { putString("state", State.UPLOADING); putInt("progress", 0); remove("error") }
                id = GlowApi.upload(input) { pct ->
                    if (isStopped) throw CancellationException("stopped")
                    Prefs.update(c) { putInt("progress", pct) }
                }
                Prefs.update(c) { putString("job_id", id); putString("state", State.PROCESSING); putString("stage", "queued"); putInt("progress", 0) }
            }

            // 2) wait while the server does its magic
            var failures = 0
            while (true) {
                if (isStopped) return@withContext Result.failure()
                val s = try {
                    GlowApi.status(id).also { failures = 0 }
                } catch (e: IOException) {
                    if (++failures > 40) throw e
                    delay(5_000); continue
                }
                when (s.state) {
                    "done" -> break
                    "failed" -> { Prefs.fail(c, s.errorCode ?: "internal"); return@withContext Result.failure() }
                    "gone" -> { Prefs.fail(c, "expired"); return@withContext Result.failure() }
                    else -> {
                        Prefs.update(c) { putString("state", State.PROCESSING); putString("stage", s.stage); putInt("progress", s.progress); putInt("queue", s.queue) }
                        foreground(c.getString(stageText(if (s.state == "queued") "queued" else s.stage)), s.progress)
                    }
                }
                delay(4_000)
            }

            // 3) download, keep a copy in the gallery, tell the doctor
            Prefs.update(c) { putString("state", State.DOWNLOADING); putInt("progress", 0) }
            val result = Prefs.resultFile(c)
            GlowApi.download(id, result) { pct -> Prefs.update(c) { putInt("progress", pct) } }
            val saved = saveToGallery(c, result)
            GlowApi.delete(id)
            Prefs.inputFile(c).delete()
            Prefs.update(c) { putString("state", State.DONE); putBoolean("gallery", saved); remove("job_id") }
            c.getSystemService(NotificationManager::class.java).notify(Notifs.ID_DONE, Notifs.done(c))
            Result.success()
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiError) {
            Prefs.fail(c, e.code); Result.failure()
        } catch (e: IOException) {
            // transient network problem: WorkManager retries with backoff; the job id (if any) is remembered
            if (runAttemptCount < 6) Result.retry() else { Prefs.fail(c, "network"); Result.failure() }
        }
    }

    /** Android 10+: writes into Movies/Glow via MediaStore (no storage permission needed). */
    private fun saveToGallery(c: Context, f: File): Boolean {
        if (Build.VERSION.SDK_INT < 29) return false
        return try {
            val name = "Glow-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(Date()) + ".mp4"
            val v = ContentValues().apply {
                put(MediaStore.Video.Media.DISPLAY_NAME, name)
                put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/Glow")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
            val uri = c.contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, v) ?: return false
            c.contentResolver.openOutputStream(uri)?.use { out -> f.inputStream().use { it.copyTo(out, 256 * 1024) } } ?: return false
            v.clear(); v.put(MediaStore.Video.Media.IS_PENDING, 0)
            c.contentResolver.update(uri, v, null, null)
            true
        } catch (_: Exception) {
            false
        }
    }
}
