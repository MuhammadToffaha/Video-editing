# Glow Studio — Android app + server

The doctor opens the app, picks a recorded video, and a few minutes later gets a finished Glow video back
(his own voice, sticker-pop scenes, captions, sound effects, Glow logo, 9:16, 4K). **No accounts, no settings, no
interaction after the pick.**

```
 Android app ──(raw video bytes, HTTPS)──► glow-server ──► Whisper ► Claude (scene plan) ► Chromium render ► ffmpeg
      ▲                                        │
      └──────── status polling + mp4 ◄─────────┘        (job id = the only credential; files auto-deleted after 48 h)
```

## What "no accounts" means here
* The server has no users, logins or tokens. `POST /v1/jobs` returns a random 192-bit **job id**; whoever holds it can
  read or delete that one job. Nobody can list jobs.
* The app stores only its single current job id. The raw recording is deleted from the server as soon as the job
  finishes; the result is deleted once the phone has downloaded it (and anyway after `GLOW_RETENTION_HOURS`, default 48).
* Abuse protection without accounts: per-IP daily limit, max upload size, max duration, and an optional shared secret
  (`GLOW_APP_KEY`) baked into the APK (it keeps casual scanners out; it is not a security boundary).

## Server (`server/`)
Pipeline (`app/pipeline.py`): ffprobe checks → voice extraction → **Whisper large-v3-turbo** (offline, 3 passes) →
**planner** → word timing → generated `scenes.js` → headless **Chromium** renders every frame of the GSAP timeline →
procedural SFX → loudness-normalised mix → H.264/AAC mp4.

| Planner | When | What it does |
|---|---|---|
| **Claude** (`app/planner.py`, default model `claude-opus-5-5`, structured JSON output) | `ANTHROPIC_API_KEY` set | Merges the three Whisper hypotheses, fixes dialect/wording, builds caption phrases on the pauses, marks key words, designs every scene (layout, stickers, bubble text). The answer is validated: unknown icons repaired, bubble words that were never spoken are dropped (no invented numbers/claims), anything malformed falls back to the rules. |
| **Rules** | no key, API error, refusal, invalid answer | Raw Whisper text on pause-snapped windows, keyword→sticker map, rotating layouts. Always works, but the wording is only as good as raw Whisper. |

Deploy (any Linux box with Docker, ≥4 CPU cores recommended; 4K takes ~10-15 min per 40 s of video on 4 cores, `GLOW_RESOLUTION=1080p` is ~3× faster):

```bash
cd server
export ANTHROPIC_API_KEY=sk-ant-...        # or `ant auth login` on the host; optional but strongly recommended
docker compose up -d --build               # listens on :8080; put HTTPS in front (Caddy/nginx/Cloud Run/…)
curl localhost:8080/healthz
```

| Env var | Default | |
|---|---|---|
| `ANTHROPIC_API_KEY` | – | enables the Claude planner |
| `GLOW_LLM_MODEL` | `claude-opus-5-5` | planner model |
| `GLOW_RESOLUTION` | `4k` | `4k` = 2160×3840, `1080p` = 1080×1920 |
| `GLOW_LANG` | `auto` | Whisper language (`ar`, `en`, …) |
| `GLOW_APP_KEY` | – | optional shared secret (header `X-Glow-Key`) |
| `GLOW_MAX_SECONDS` / `GLOW_MAX_UPLOAD_MB` | 600 / 2048 | limits |
| `GLOW_MAX_JOBS_PER_IP_PER_DAY` | 20 | |
| `GLOW_RETENTION_HOURS` | 48 | |

API: `POST /v1/jobs` (body = raw video) · `GET /v1/jobs/{id}` · `GET /v1/jobs/{id}/video` · `DELETE /v1/jobs/{id}` · `GET /healthz`.

Run locally without Docker (needs ffmpeg, Node + Playwright Chromium, Python 3.11+):
`pip install -r requirements.txt`, download the Whisper model into `server/models/` (see the `RUN` in the Dockerfile),
then `uvicorn app.main:app --port 8080`. Tests: `python3 -m tests.test_planner`.

## Android app (`android/`)
Kotlin + Jetpack Compose, minSdk 26, no third-party network libraries. One screen: **Choose video** → progress →
preview / share. A WorkManager foreground job does upload → poll → download → save to *Movies/Glow* → notification, so
the doctor can lock the phone or close the app. Arabic and English strings (RTL handled automatically).

```bash
cd android
# point the app at your server (https in production):
./gradlew assembleDebug -PGLOW_SERVER_URL=https://glow.example.com -PGLOW_APP_KEY=...
# → app/build/outputs/apk/debug/app-debug.apk   (side-load it, or sign a release build with your own keystore:
#   ./gradlew assembleRelease -PGLOW_KEYSTORE=/path/key.jks -PGLOW_KEYSTORE_PASSWORD=... -PGLOW_KEY_ALIAS=...)
```
Needs JDK 17+ and the Android SDK (platform 34, build-tools 34.0.0).

## Status / honesty notes
* Verified here: the full server pipeline end-to-end (upload → finished 1080p mp4, rules planner), the planner/scene
  generator unit tests, API behaviour.
* **Not verified here:** the Claude planner against the live API (no key in the sandbox; its validation and fallback are
  unit-tested), the Docker image build (no Docker daemon in the sandbox), and the Android app compile/run (the Android SDK
  license step was not permitted in the sandbox, so the sources are unbuilt and untested on a device).
* The visuals only illustrate what was said; the planner is instructed (and checked) not to add numbers or claims.
