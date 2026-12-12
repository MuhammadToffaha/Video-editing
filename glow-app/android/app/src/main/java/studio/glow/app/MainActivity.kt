package studio.glow.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.MediaController
import android.widget.VideoView
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import kotlinx.coroutines.launch
import java.util.concurrent.TimeUnit

private val Pink = Color(0xFFFF5C8A)
private val Coral = Color(0xFFCD5A50)
private val Plum = Color(0xFF5B3A5E)
private val Cream = Color(0xFFFFF4F1)
private val Lav = Color(0xFFEDE7FF)

class MainActivity : ComponentActivity() {
    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        setContent {
            MaterialTheme(colorScheme = lightColorScheme(primary = Pink, onPrimary = Color.White, secondary = Coral, onSurface = Plum, background = Cream)) {
                Root()
            }
        }
    }
}

/** Copies the picked video into app storage (the picker grant is temporary), then hands everything to the worker. */
private fun startJob(ctx: Context, uri: Uri) {
    Prefs.reset(ctx)
    Prefs.update(ctx) { putString("state", State.PREPARING) }
    AppScope.launch {
        try {
            GlowApi.importVideo(ctx, uri, Prefs.inputFile(ctx))
            enqueue(ctx)
        } catch (_: Exception) {
            Prefs.fail(ctx, "unreadable_video")
        }
    }
}

private fun enqueue(ctx: Context) {
    val req = OneTimeWorkRequestBuilder<GlowWorker>()
        .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        .setBackoffCriteria(BackoffPolicy.LINEAR, 30, TimeUnit.SECONDS)
        .build()
    WorkManager.getInstance(ctx).enqueueUniqueWork("glow-job", ExistingWorkPolicy.REPLACE, req)
}

private fun cancelJob(ctx: Context) {
    WorkManager.getInstance(ctx).cancelUniqueWork("glow-job")
    val id = Prefs.jobId(ctx)
    Prefs.reset(ctx)
    if (id.isNotEmpty()) AppScope.launch { GlowApi.delete(id) }
}

private fun retryJob(ctx: Context) {
    if (!Prefs.inputFile(ctx).exists()) { Prefs.reset(ctx); return }
    Prefs.update(ctx) { remove("job_id"); remove("error"); putString("state", State.PREPARING); putInt("progress", 0) }
    enqueue(ctx)
}

private fun share(ctx: Context) {
    val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", Prefs.resultFile(ctx))
    val send = Intent(Intent.ACTION_SEND).setType("video/mp4").putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    ctx.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

@Composable
private fun Root() {
    val ctx = LocalContext.current
    val ui by remember { Prefs.flow(ctx) }.collectAsStateWithLifecycle(initialValue = JobUi())
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri -> if (uri != null) startJob(ctx, uri) }
    val pick = { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly)) }

    Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color(0xFFFFE3EA), Cream, Lav)))) {
        Column(
            Modifier.fillMaxSize().systemBarsPadding().padding(horizontal = 24.dp, vertical = 16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(stringResource(R.string.app_name), fontSize = 30.sp, fontWeight = FontWeight.Black, color = Coral)
            Spacer(Modifier.height(20.dp))
            when (ui.state) {
                State.IDLE -> Idle(pick)
                State.DONE -> Done(ui, onNew = pick)
                State.FAILED -> Failed(ui, onRetry = { retryJob(ctx) }, onNew = pick)
                else -> Working(ui, onCancel = { cancelJob(ctx) })
            }
        }
    }
}

@Composable
private fun Idle(onPick: () -> Unit) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(R.string.tagline), fontSize = 24.sp, fontWeight = FontWeight.Bold, color = Plum, textAlign = TextAlign.Center)
        Spacer(Modifier.height(14.dp))
        Text(stringResource(R.string.how_it_works), fontSize = 16.sp, color = Plum.copy(alpha = .75f), textAlign = TextAlign.Center)
        Spacer(Modifier.height(36.dp))
        Button(
            onClick = onPick,
            modifier = Modifier.fillMaxWidth().height(72.dp),
            shape = RoundedCornerShape(36.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Pink),
        ) { Text(stringResource(R.string.pick_video), fontSize = 22.sp, fontWeight = FontWeight.Bold) }
    }
}

@Composable
private fun stageLabel(ui: JobUi): String = when (ui.state) {
    State.PREPARING -> stringResource(R.string.preparing)
    State.UPLOADING -> stringResource(R.string.uploading) + "  " + ui.progress + "%"
    State.DOWNLOADING -> stringResource(R.string.downloading) + "  " + ui.progress + "%"
    else -> when (ui.stage) {
        "checking" -> stringResource(R.string.stage_checking)
        "listening" -> stringResource(R.string.stage_listening)
        "planning" -> stringResource(R.string.stage_planning)
        "designing" -> stringResource(R.string.stage_designing)
        "finishing" -> stringResource(R.string.stage_finishing)
        else -> stringResource(R.string.queued)
    }
}

@Composable
private fun Working(ui: JobUi, onCancel: () -> Unit) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stageLabel(ui), fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Plum, textAlign = TextAlign.Center)
        Spacer(Modifier.height(20.dp))
        val determinate = ui.state != State.PREPARING && !(ui.state == State.PROCESSING && ui.progress <= 0)
        if (determinate) {
            LinearProgressIndicator(progress = { ui.progress / 100f }, Modifier.fillMaxWidth().height(10.dp).clip(RoundedCornerShape(5.dp)), color = Pink, trackColor = Color.White)
        } else {
            LinearProgressIndicator(Modifier.fillMaxWidth().height(10.dp).clip(RoundedCornerShape(5.dp)), color = Pink, trackColor = Color.White)
        }
        if (ui.state == State.PROCESSING && ui.queue > 0) {
            Spacer(Modifier.height(12.dp))
            Text(stringResource(R.string.queue_position, ui.queue), fontSize = 15.sp, color = Plum.copy(alpha = .75f))
        }
        Spacer(Modifier.height(28.dp))
        Text(stringResource(R.string.close_hint), fontSize = 15.sp, color = Plum.copy(alpha = .75f), textAlign = TextAlign.Center)
        Spacer(Modifier.height(28.dp))
        OutlinedButton(onClick = onCancel) { Text(stringResource(R.string.cancel), color = Coral) }
    }
}

@Composable
private fun Done(ui: JobUi, onNew: () -> Unit) {
    val ctx = LocalContext.current
    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(R.string.done_title), fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Plum)
        if (ui.savedToGallery) Text(stringResource(R.string.saved_gallery), fontSize = 14.sp, color = Plum.copy(alpha = .7f))
        Spacer(Modifier.height(12.dp))
        AndroidView(
            modifier = Modifier.weight(1f).aspectRatio(9f / 16f).clip(RoundedCornerShape(24.dp)).background(Color.Black),
            factory = { c ->
                VideoView(c).apply {
                    setVideoPath(Prefs.resultFile(c).absolutePath)
                    setMediaController(MediaController(c).also { it.setAnchorView(this) })
                    setOnPreparedListener { it.isLooping = true; start() }
                }
            },
        )
        Spacer(Modifier.height(16.dp))
        Button(
            onClick = { share(ctx) },
            modifier = Modifier.fillMaxWidth().height(60.dp),
            shape = RoundedCornerShape(30.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Pink),
        ) { Text(stringResource(R.string.share), fontSize = 20.sp, fontWeight = FontWeight.Bold) }
        Spacer(Modifier.height(8.dp))
        OutlinedButton(onClick = onNew, modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(26.dp)) {
            Text(stringResource(R.string.new_video), color = Coral, fontSize = 17.sp)
        }
    }
}

private val RETRYABLE = setOf("network", "busy", "server", "internal", "expired", "rate_limited")

@Composable
private fun Failed(ui: JobUi, onRetry: () -> Unit, onNew: () -> Unit) {
    val msg = when (ui.error) {
        "no_audio" -> R.string.err_no_audio
        "no_speech" -> R.string.err_no_speech
        "too_long" -> R.string.err_too_long
        "too_short" -> R.string.err_too_short
        "unreadable_video" -> R.string.err_unreadable
        "too_large" -> R.string.err_too_large
        "rate_limited" -> R.string.err_rate
        "busy" -> R.string.err_busy
        "network" -> R.string.err_network
        "expired" -> R.string.err_expired
        else -> R.string.err_server
    }
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(R.string.failed_title), fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Plum, textAlign = TextAlign.Center)
        Spacer(Modifier.height(12.dp))
        Text(stringResource(msg), fontSize = 17.sp, color = Plum.copy(alpha = .8f), textAlign = TextAlign.Center)
        Spacer(Modifier.height(28.dp))
        if (ui.error in RETRYABLE) {
            Button(onClick = onRetry, modifier = Modifier.fillMaxWidth().height(60.dp), shape = RoundedCornerShape(30.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Pink)) { Text(stringResource(R.string.retry), fontSize = 20.sp, fontWeight = FontWeight.Bold) }
            Spacer(Modifier.height(8.dp))
        }
        OutlinedButton(onClick = onNew, modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(26.dp)) {
            Text(stringResource(R.string.new_video), color = Coral, fontSize = 17.sp)
        }
    }
}
