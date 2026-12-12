"""Speech recognition (sherpa-onnx Whisper turbo, fully offline) + pause detection.

Whisper has no word timestamps and drops the tail of long chunks, so we run three
short-window passes (2.4 / 3.2 / 4.5 s) cut at the quietest point and hand all three
hypotheses to the planner, which merges them. Pauses anchor the phrase boundaries.
"""
from __future__ import annotations

import os
import threading
import wave
from pathlib import Path

import numpy as np

MODELS = Path(os.environ.get("GLOW_MODELS", Path(__file__).resolve().parent.parent / "models"))
WHISPER = MODELS / "sherpa-onnx-whisper-turbo"
SR = 16000

# Whisper loves to invent these on silence / music tails.
HALLUCINATIONS = (
    "اشتركوا في القناة", "اشترك في القناة", "ترجمة", "subscribe", "thanks for watching",
    "thank you for watching", "amara.org", "شكرا للمشاهدة", "شكرًا للمشاهدة",
)

_lock = threading.Lock()
_rec: dict[str, object] = {}


def _recognizer(lang: str):
    import sherpa_onnx

    key = lang or "auto"
    with _lock:
        if key not in _rec:
            _rec[key] = sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=str(WHISPER / "turbo-encoder.int8.onnx"),
                decoder=str(WHISPER / "turbo-decoder.int8.onnx"),
                tokens=str(WHISPER / "turbo-tokens.txt"),
                language="" if key == "auto" else key,
                task="transcribe",
                num_threads=int(os.environ.get("GLOW_ASR_THREADS", os.cpu_count() or 4)),
            )
        return _rec[key]


def load_wav16(path: str | Path) -> np.ndarray:
    """16 kHz mono int16 wav -> int16 array."""
    with wave.open(str(path)) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1, "expected 16k mono wav"
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def energy(x: np.ndarray, hop: int = 160) -> np.ndarray:
    n = len(x) // hop
    xf = x[: n * hop].astype(np.float64).reshape(n, hop)
    return np.sqrt((xf ** 2).mean(axis=1))


def pauses(x: np.ndarray) -> list[tuple[float, float]]:
    """Low-energy gaps >= 70 ms (10 ms resolution). Same rule as scripts/pauses.py."""
    e = energy(x)
    if len(e) == 0:
        return []
    th = max(np.percentile(e, 15) * 1.6, 150)
    low = e < th
    res, i, n = [], 0, len(e)
    while i < n:
        if low[i]:
            j = i
            while j < n and low[j]:
                j += 1
            if j - i >= 7:
                res.append((round(i / 100, 2), round(j / 100, 2)))
            i = j
        else:
            i += 1
    return res


def speech_end(x: np.ndarray, ps: list[tuple[float, float]]) -> float:
    """End of the last real speech: start of a trailing pause that runs to the end of the file."""
    dur = len(x) / SR
    if ps and dur - ps[-1][1] < 0.15 and ps[-1][1] - ps[-1][0] >= 0.25:
        return ps[-1][0]
    return dur


def speech_start(ps: list[tuple[float, float]]) -> float:
    return ps[0][1] if ps and ps[0][0] < 0.05 else 0.0


def speech_ratio(ps: list[tuple[float, float]], a: float, b: float) -> float:
    """Fraction of [a,b] that is NOT a pause."""
    if b <= a:
        return 0.0
    silent = sum(max(0.0, min(b, pb) - max(a, pa)) for pa, pb in ps)
    return 1.0 - silent / (b - a)


def chunks(x: np.ndarray, lang: str, target: float, end_t: float | None = None) -> list[dict]:
    """Whisper over ~`target`-second windows cut at the quietest point."""
    rec = _recognizer(lang)
    xf = x.astype(np.float32) / 32768
    hop = 160
    n = len(x) // hop
    es = np.convolve(energy(x), np.ones(5) / 5, "same")
    end_t = end_t if end_t is not None else n / 100
    cuts, t = [0.0], 0.0
    while end_t - t > target * 1.4:
        a, b = int((t + target * 0.7) * 100), int((t + target * 1.3) * 100)
        t = (a + int(np.argmin(es[a:b]))) / 100
        cuts.append(t)
    cuts.append(end_t)
    out = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        s = rec.create_stream()
        # Arabic needs many tokens per second; the default (6) silently truncates the end of a chunk.
        for k, v in (("max_tokens_per_second", "20"), ("max_context_tokens", "448")):
            try:
                s.set_option(k, v)
            except Exception:
                pass
        s.accept_waveform(SR, xf[int(a * SR): int(b * SR)])
        rec.decode_stream(s)
        out.append({"start": round(a, 2), "end": round(b, 2), "text": s.result.text.strip()})
    return out


def is_hallucination(text: str) -> bool:
    t = text.strip().lower()
    return not t or any(h.lower() in t for h in HALLUCINATIONS)


def transcribe(wav16: str | Path, lang: str = "auto", progress=lambda f: None) -> dict:
    """Three passes + pauses. Returns everything the planner needs."""
    x = load_wav16(wav16)
    ps = pauses(x)
    end_t = speech_end(x, ps)
    passes = {}
    for i, target in enumerate((3.2, 2.4, 4.5)):
        segs = chunks(x, lang, target, end_t)
        segs = [s for s in segs if not (is_hallucination(s["text"]) and speech_ratio(ps, s["start"], s["end"]) < 0.5)]
        segs = [s for s in segs if s["text"]]
        passes[str(target)] = segs
        progress((i + 1) / 3)
    return {"duration": len(x) / SR, "speech_start": speech_start(ps), "speech_end": end_t, "pauses": ps, "passes": passes}
