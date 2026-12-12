package studio.glow.app

import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat

object Notifs {
    const val CH_PROGRESS = "glow_progress"
    const val CH_DONE = "glow_done"
    const val ID_PROGRESS = 1
    const val ID_DONE = 2

    private fun open(c: Context): PendingIntent = PendingIntent.getActivity(
        c, 0, Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    fun progress(c: Context, text: String, pct: Int): Notification =
        NotificationCompat.Builder(c, CH_PROGRESS)
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setContentTitle(c.getString(R.string.app_name))
            .setContentText(text)
            .setProgress(100, pct.coerceIn(0, 100), pct <= 0)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open(c))
            .build()

    fun done(c: Context): Notification =
        NotificationCompat.Builder(c, CH_DONE)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle(c.getString(R.string.notif_done))
            .setContentText(c.getString(R.string.notif_done_text))
            .setAutoCancel(true)
            .setContentIntent(open(c))
            .build()
}
