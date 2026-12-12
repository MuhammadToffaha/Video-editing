"""Glow Studio API - anonymous, account-free.

Every upload becomes a job whose random 192-bit id is the only credential (a "capability URL"):
whoever holds the id can read/delete that job, nobody can list or guess others. Jobs and their
files are deleted after GLOW_RETENTION_HOURS. One job is rendered at a time (CPU bound), FIFO.

POST   /v1/jobs            body = raw video bytes (any container ffmpeg reads)   -> {id}
GET    /v1/jobs/{id}       -> {state: queued|processing|done|failed, stage, progress, queue_position, error_code}
GET    /v1/jobs/{id}/video -> the finished mp4 (HTTP range supported)
DELETE /v1/jobs/{id}
GET    /healthz
"""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import shutil
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import pipeline

logging.basicConfig(level=os.environ.get("GLOW_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("glow.api")

DATA = Path(os.environ.get("GLOW_DATA", "/data" if Path("/data").exists() else "data")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = int(float(os.environ.get("GLOW_MAX_UPLOAD_MB", 2048)) * 1024 * 1024)
RETENTION_H = float(os.environ.get("GLOW_RETENTION_HOURS", 48))
APP_KEY = os.environ.get("GLOW_APP_KEY", "")            # optional shared secret baked into the app (not an account)
PER_IP_PER_DAY = int(os.environ.get("GLOW_MAX_JOBS_PER_IP_PER_DAY", 20))
MIN_FREE_GB = float(os.environ.get("GLOW_MIN_FREE_GB", 5))

app = FastAPI(title="Glow Studio", docs_url=None, redoc_url=None, openapi_url=None)
jobs_q: "queue.Queue[str]" = queue.Queue()
_lock = threading.Lock()
_pending: list[str] = []                                  # ids in FIFO order, for queue positions
_ip_hits: dict[str, deque] = defaultdict(deque)


# ---------------------------------------------------------------------------------------- state
def jdir(job_id: str) -> Path:
    if not job_id.replace("-", "").replace("_", "").isalnum() or len(job_id) > 64:
        raise HTTPException(404)
    return DATA / job_id


def read(job_id: str) -> dict:
    f = jdir(job_id) / "job.json"
    if not f.exists():
        raise HTTPException(404)
    return json.loads(f.read_text())


def write(job_id: str, **upd) -> dict:
    with _lock:
        f = jdir(job_id) / "job.json"
        if not f.parent.exists():                      # job was deleted while running
            return {}
        cur = json.loads(f.read_text()) if f.exists() else {}
        cur.update(upd, updated=time.time())
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur))
        tmp.replace(f)
        return cur


def public(job_id: str) -> dict:
    j = read(job_id)
    pos = 0
    if j["state"] == "queued":
        with _lock:
            pos = _pending.index(job_id) + 1 if job_id in _pending else 0
    return {"id": job_id, "state": j["state"], "stage": j.get("stage", ""), "progress": round(j.get("progress", 0)),
            "queue_position": pos, "error_code": j.get("error_code")}


def auth(request: Request) -> None:
    if APP_KEY and not secrets.compare_digest(request.headers.get("x-glow-key", ""), APP_KEY):
        raise HTTPException(401)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))


# ---------------------------------------------------------------------------------------- worker
def worker() -> None:
    while True:
        job_id = jobs_q.get()
        try:
            if not (jdir(job_id) / "job.json").exists():           # deleted while queued
                continue
            with _lock:
                if job_id in _pending:
                    _pending.remove(job_id)
            write(job_id, state="processing", stage="checking", progress=1)
            pipeline.run(jdir(job_id), lambda stage, pct, jid=job_id: write(jid, stage=stage, progress=float(pct)))
            write(job_id, state="done", stage="done", progress=100)
        except pipeline.PipelineError as e:
            log.warning("job %s failed: %s", job_id, e)
            write(job_id, state="failed", error_code=e.code)
        except ValueError as e:                                     # planner: no_speech
            write(job_id, state="failed", error_code=str(e) if str(e) == "no_speech" else "internal")
        except Exception:
            log.exception("job %s crashed", job_id)
            write(job_id, state="failed", error_code="internal")
        finally:
            _purge_big_files(job_id)


def _purge_big_files(job_id: str) -> None:
    d = jdir(job_id)
    for name in ("proj", "work"):
        shutil.rmtree(d / name, ignore_errors=True)
    for p in d.glob("input*"):
        p.unlink(missing_ok=True)                                   # never keep the doctor's raw recording longer than needed


def janitor() -> None:
    while True:
        time.sleep(600)
        cutoff = time.time() - RETENTION_H * 3600
        for d in DATA.iterdir():
            try:
                if d.is_dir() and (d / "job.json").exists() and json.loads((d / "job.json").read_text()).get("updated", 0) < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
            except Exception:
                log.exception("janitor")


@app.on_event("startup")
def startup() -> None:
    # resume: anything that was queued/processing when the server stopped goes back in the queue
    for d in sorted(DATA.iterdir(), key=lambda p: p.stat().st_mtime):
        f = d / "job.json"
        if f.exists():
            j = json.loads(f.read_text())
            if j.get("state") in ("queued", "processing") and any(d.glob("input*")):
                write(d.name, state="queued", stage="queued", progress=0)
                _pending.append(d.name)
                jobs_q.put(d.name)
            elif j.get("state") in ("queued", "processing"):
                write(d.name, state="failed", error_code="internal")
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=janitor, daemon=True).start()


# ---------------------------------------------------------------------------------------- routes
@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "queued": len(_pending), "resolution": pipeline.RESOLUTION,
            "planner": "claude" if (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")) else "rules"}


@app.post("/v1/jobs")
async def create_job(request: Request) -> JSONResponse:
    auth(request)
    ip = client_ip(request)
    hits = _ip_hits[ip]
    while hits and hits[0] < time.time() - 86400:
        hits.popleft()
    if len(hits) >= PER_IP_PER_DAY:
        raise HTTPException(429, "daily limit reached")
    if shutil.disk_usage(DATA).free < MIN_FREE_GB * 1024 ** 3:
        raise HTTPException(503, "server is full, try again later")
    declared = int(request.headers.get("content-length") or 0)
    if declared > MAX_UPLOAD:
        raise HTTPException(413, "video too large")

    job_id = secrets.token_urlsafe(24)
    d = DATA / job_id
    d.mkdir()
    size = 0
    try:
        with open(d / "input.bin", "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "video too large")
                f.write(chunk)
        if size < 1024:
            raise HTTPException(400, "empty upload")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    hits.append(time.time())
    write(job_id, state="queued", stage="queued", progress=0, created=time.time())
    with _lock:
        _pending.append(job_id)
    jobs_q.put(job_id)
    return JSONResponse({"id": job_id}, status_code=201)


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    auth(request)
    return public(job_id)


@app.get("/v1/jobs/{job_id}/video")
def get_video(job_id: str, request: Request) -> FileResponse:
    auth(request)
    j = read(job_id)
    f = jdir(job_id) / "result.mp4"
    if j["state"] != "done" or not f.exists():
        raise HTTPException(409, "not ready")
    return FileResponse(f, media_type="video/mp4", filename="glow-video.mp4")


@app.delete("/v1/jobs/{job_id}")
def delete_job(job_id: str, request: Request) -> dict:
    auth(request)
    read(job_id)
    with _lock:
        if job_id in _pending:
            _pending.remove(job_id)
    shutil.rmtree(jdir(job_id), ignore_errors=True)
    return {"deleted": True}
