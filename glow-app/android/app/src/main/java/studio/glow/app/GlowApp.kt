package studio.glow.app

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob

/** Lives as long as the process; used for work that must survive the activity (copying the picked video). */
object AppScope : CoroutineScope by CoroutineScope(SupervisorJob() + Dispatchers.IO)

class GlowApp : Application() {
    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(Notifs.CH_PROGRESS, getString(R.string.notif_channel_progress), NotificationManager.IMPORTANCE_LOW))
            nm.createNotificationChannel(NotificationChannel(Notifs.CH_DONE, getString(R.string.notif_channel_done), NotificationManager.IMPORTANCE_DEFAULT))
        }
    }
}
