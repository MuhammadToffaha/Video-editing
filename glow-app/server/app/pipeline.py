"""The whole 'magic', no human in the loop:

video -> ffprobe checks -> voice + 16 k mono -> Whisper (3 passes) -> planner (Claude, or rules)
      -> transcript timing -> scenes.js -> headless-Chromium render (GSAP timeline) -> SFX + mix -> mp4
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from . import asr, planner, scenegen

log = logging.getLogger("glow.pipeline")

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine"
ASSETS = ROOT / "assets"
MAX_SECONDS = float(os.environ.get("GLOW_MAX_SECONDS", 600))
RESOLUTION = os.environ.get("GLOW_RESOLUTION", "4k").lower()          # "4k" (2160x3840) or "1080p"
DSF = "2" if RESOLUTION in ("4k", "2160p") else "1"
LANG = os.environ.get("GLOW_LANG", "auto")                            # whisper language, "auto" = detect
WORKERS = os.environ.get("GLOW_RENDER_WORKERS", str(max(1, min(8, (os.cpu_count() or 4)))))
CRF = os.environ.get("GLOW_CRF", "18")

Status = Callable[..., None]


class PipelineError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def sh(cmd: list[str], log_file: Path, cwd: Path | None = None, env: dict | None = None) -> None:
    with open(log_file, "ab") as lf:
        lf.write(("\n$ " + " ".join(cmd) + "\n").encode())
        lf.flush()
        r = subprocess.run(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT, env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise PipelineError("internal", f"{cmd[0]} exited {r.returncode}")


def probe(video: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration:format=duration",
                        "-of", "json", str(video)], capture_output=True, text=True)
    if r.returncode != 0:
        raise PipelineError("unreadable_video", r.stderr[-200:])
    info = json.loads(r.stdout or "{}")
    kinds = {s.get("codec_type") for s in info.get("streams", [])}
    dur = float(info.get("format", {}).get("duration") or 0)
    if "audio" not in kinds:
        raise PipelineError("no_audio")
    if dur < 3:
        raise PipelineError("too_short")
    if dur > MAX_SECONDS:
        raise PipelineError("too_long", str(MAX_SECONDS))
    return {"duration": dur}


def run(job_dir: Path, status: Status) -> Path:
    """Process <job_dir>/input.* and return the path of the finished mp4."""
    t_start = time.time()
    src = next(p for p in job_dir.iterdir() if p.name.startswith("input"))
    logf = job_dir / "log.txt"
    work = job_dir / "work"
    work.mkdir(exist_ok=True)

    status("checking", 2)
    probe(src)

    status("listening", 4)
    sh(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(work / "asr16k.wav")], logf)

    status("listening", 6)
    tr = asr.transcribe(work / "asr16k.wav", LANG, progress=lambda f: status("listening", 6 + 22 * f))
    (job_dir / "asr.json").write_text(json.dumps(tr, ensure_ascii=False))
    if not any(tr["passes"].values()):
        raise PipelineError("no_speech")

    status("planning", 30)
    plan = planner.plan(tr)
    (job_dir / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1))
    log.info("job %s planned by %s: %d phrases, %d scenes", job_dir.name, plan["source"], len(plan["phrases"]), len(plan["scenes"]))
    speech_end = max(p[1] for p in plan["phrases"])

    status("planning", 34)
    sh(["ffmpeg", "-v", "error", "-y", "-t", f"{speech_end + 0.4:.2f}", "-i", str(src), "-vn", "-ac", "2", "-ar", "48000",
        str(work / "voice_raw.wav")], logf)

    # ---- project dir for the engine (self-contained; Chromium reads files relative to it) ----
    proj = job_dir / "proj"
    if proj.exists():
        shutil.rmtree(proj)
    proj.mkdir()
    for d in ("composition", "scripts"):
        shutil.copytree(ENGINE / d, proj / d)
    shutil.copytree(ASSETS, proj / "assets")
    (proj / "data").mkdir()
    (proj / "work").mkdir()
    shutil.copy(work / "voice_raw.wav", proj / "work" / "voice_raw.wav")
    shutil.copy(work / "asr16k.wav", proj / "work" / "asr16k.wav")

    (proj / "data" / "transcript.source.json").write_text(
        json.dumps({"max_chars": 21, "max_words": 4, "phrases": plan["phrases"]}, ensure_ascii=False))
    sh(["python3", "-I", "scripts/build_transcript.py", "work/asr16k.wav"], logf, cwd=proj)
    tj = json.loads((proj / "data" / "transcript.json").read_text())
    (proj / "composition" / "transcript.js").write_text("window.TRANSCRIPT=" + json.dumps(tj, ensure_ascii=False) + ";")
    js, duration, _ = scenegen.generate(plan, tj)
    (proj / "composition" / "scenes.js").write_text(js)

    # ---- render every frame ----
    status("designing", 36)
    n = int(subprocess.run(["node", "scripts/render.mjs", "frames"], cwd=proj, capture_output=True, text=True,
                           env={**os.environ, "DSF": DSF}).stdout.strip().splitlines()[-1])
    out_dir = proj / "work" / "out"
    with open(logf, "ab") as lf:
        p = subprocess.Popen(["bash", "scripts/02_render_all.sh"], cwd=proj, stdout=lf, stderr=subprocess.STDOUT,
                             env={**os.environ, "DSF": DSF, "WORKERS": WORKERS})
        while p.poll() is None:
            done = len(list(out_dir.glob("*.jpg"))) if out_dir.exists() else 0
            status("designing", 36 + 50 * min(1.0, done / max(1, n)))
            time.sleep(2)
    if p.returncode != 0 or len(list(out_dir.glob("*.jpg"))) < n:
        raise PipelineError("internal", "render failed")

    # ---- sound + final encode ----
    status("finishing", 87)
    sh(["node", "scripts/render.mjs", "cues", "work/cues.json"], logf, cwd=proj)
    sh(["python3", "-I", "scripts/sfx.py", "work/cues.json", "work/sfx.wav"], logf, cwd=proj)
    status("finishing", 90)
    (proj / "out").mkdir(exist_ok=True)
    sh(["bash", "scripts/03_mix_and_encode.sh"], logf, cwd=proj, env={"OUT": "out/video.mp4", "CRF": CRF})
    result = job_dir / "result.mp4"
    shutil.move(str(proj / "out" / "video.mp4"), result)
    shutil.rmtree(proj, ignore_errors=True)   # frames are GBs; keep only plan/asr/log for debugging
    shutil.rmtree(work, ignore_errors=True)
    log.info("job %s done in %.0fs", job_dir.name, time.time() - t_start)
    return result
