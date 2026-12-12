"""Turns the raw ASR output into (a) clean caption phrases and (b) a scene plan.

Primary path : Claude (structured JSON output) merges the three Whisper hypotheses, fixes the
               wording, marks key words and designs the scenes.
Fallback path: deterministic rules. Used when there is no API key, the call fails, the answer is
               refused, or the answer does not validate. The app never needs the doctor to intervene.
"""
from __future__ import annotations

import json
import logging
import os
import re

log = logging.getLogger("glow.planner")

MODEL = os.environ.get("GLOW_LLM_MODEL", "claude-opus-5-5")

ICONS = [
    "lipstick", "lipgloss", "nailpolish", "compact", "cushion", "palette", "brush", "blushbrush", "mascara",
    "perfume", "sheetmask", "cottonpad", "sunscreen", "foam", "guasha", "dropper", "jar", "bottle", "washbottle",
    "tube", "pumpb", "gift", "bubbles", "drop", "heart", "star", "spark", "flame", "shield", "chat", "flask",
    "info", "molecule", "microscope", "stethoscope", "clipboard", "bandage", "pimple", "faceacne", "redface",
    "dryface", "cactus", "germ", "face", "factory", "store", "play", "eyes", "burst", "qmark", "check", "cross",
    "plus", "arrowR", "arrowL", "arrowUp", "warning", "percent", "clock", "calendar", "dice", "refresh",
    "magnifier", "lock",
]
# layout -> number of stickers it expects
LAYOUTS = {"hero": 1, "burst": 1, "pair": 2, "row3": 3, "row4": 4, "equation": 3}
STYLES = ["plain", "pink", "yellow", "latin"]

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["language", "phrases", "scenes"],
    "properties": {
        "language": {"type": "string"},
        "phrases": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["start", "end", "text"],
            "properties": {"start": {"type": "number"}, "end": {"type": "number"}, "text": {"type": "string"}}}},
        "scenes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["first_phrase", "last_phrase", "layout", "stickers", "bubble_text", "bubble_style", "brand_card"],
            "properties": {
                "first_phrase": {"type": "integer"}, "last_phrase": {"type": "integer"},
                "layout": {"type": "string", "enum": list(LAYOUTS)},
                "stickers": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False, "required": ["icon", "word"],
                    "properties": {"icon": {"type": "string", "enum": ICONS}, "word": {"type": "string"}}}},
                "bubble_text": {"type": "string"},
                "bubble_style": {"type": "string", "enum": STYLES},
                "brand_card": {"type": "boolean"}}}},
    },
}

SYSTEM = """You are the editor behind "Glow Studio": a doctor films himself talking to the camera, and you turn the SPEECH into a vertical (9:16) sticker-pop explainer video. The picture of the speaker is removed; only his voice stays, so each spoken idea must be illustrated by kawaii stickers and a short bubble of his own words.

You receive JSON with: duration, speech_start, speech_end, pauses ([start,end] gaps in seconds) and three Whisper hypotheses of the same audio (passes "3.2", "2.4", "4.5" = window sizes; each segment has start/end/text). Whisper drops the tail of long chunks and may hallucinate on silence, so merge the three hypotheses and correct the wording with your own knowledge of the language and dialect (keep the speaker's dialect, e.g. Egyptian Arabic; keep brand and product names exactly as spoken, Latin spelling for Latin names).

Return ONLY the JSON that matches the schema.

PHRASES (these become the burned-in captions and the timing anchors)
- One spoken idea per phrase, about 1-4 seconds, at most ~9 words. Phrase edges must sit on pauses (start at the end of a pause, end at the start of the next one) and stay inside [speech_start, speech_end]. Phrases must not overlap and must be in time order.
- Drop anything after speech_end and any hallucinated filler ("subscribe to the channel", "thanks for watching", etc.) that was not really spoken.
- Text: plain words, no punctuation marks. Put a leading * on the 1-2 most important words of the phrase (key words are highlighted in the caption). Join a multi-word Latin name with an underscore (Glow_Cosmetics_Store).

SCENES (each scene is one full-screen sticker composition)
- Group 1-3 consecutive phrases per scene; every phrase belongs to exactly one scene, scenes in order, each at least ~1.8 s long.
- layout and sticker count: hero=1, burst=1 (hero + sparkles), pair=2, row3=3, row4=4, equation=3 (a + b -> c). Vary layouts; do not repeat the same layout more than twice in a row.
- stickers: choose icons that really illustrate what he says (a bottle for products, a face for skin, a brush for hair, a calendar for dates, a gift for free items, a store for the shop, a heart for care, a shield for protection, a clipboard for steps, etc.). `word` = the single word, exactly as written in the phrase text without the *, at which that sticker should pop; use "" for the first sticker (it appears with the scene). No duplicate icons inside a scene.
- bubble_text: 1-4 words COPIED from what he says in that scene (a * before a word highlights it). bubble_style: "latin" if it is Latin text such as a product name, otherwise "plain", "pink" or "yellow" for variety.
- brand_card: true only in the scene where he names the store/brand "Glow" (a logo card is shown); otherwise false.

CONTENT RULES (health, skincare and medical talk)
- The visuals only ILLUSTRATE his words. Never add numbers, percentages, prices, results, before/after or claims he did not say. Keep his caveats (irritation, dryness, patch test, see a doctor) prominent.
- Calm tone for dermatology advice: avoid alarming icons (flame, redface, warning, germ) unless he explicitly warns about exactly that.
"""


# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------
_PUNCT = re.compile(r"[\s \.,;:!?؟،؛\"'“”«»()\[\]{}\-–—_*]+")


def norm_word(w: str) -> str:
    return _PUNCT.sub("", w)


def clean_text(t: str) -> str:
    t = re.sub(r"[\.,;:!?؟،؛\"“”«»()\[\]{}…]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def tokens(text: str) -> list[str]:
    return [w for w in text.split(" ") if norm_word(w)]


STOP = set("""و في من على إلى الى عن مع ان إن أن كل ده دي دا هو هي ما مش لا يعني بس لو كده كدة اللي الي ال
the a an and or of to in on at is are was it this that for with be as by""".split())


# --------------------------------------------------------------------------------------------
# validation of the LLM answer
# --------------------------------------------------------------------------------------------
def validate_llm(data: dict, tr: dict) -> dict | None:
    """Return a clean plan or None if the answer cannot be trusted."""
    try:
        s0, s1 = tr["speech_start"], tr["speech_end"]
        phrases, last_end = [], 0.0
        for p in data["phrases"]:
            a, b, text = float(p["start"]), float(p["end"]), p["text"].strip()
            text = " ".join(tokens(text)).replace("_", "\u00a0")
            if not text:
                continue
            a = max(a, last_end, s0 - 0.05)
            b = min(b, s1 + 0.1)
            if b - a < 0.3:
                continue
            phrases.append([round(a, 2), round(b, 2), text])
            last_end = b
        if len(phrases) < 1:
            return None
        spoken = " ".join(p[2] for p in phrases).lower()
        scenes, cursor = [], 0
        for sc in sorted(data["scenes"], key=lambda s: s["first_phrase"]):
            f, l = int(sc["first_phrase"]), int(sc["last_phrase"])
            f = max(f, cursor)
            l = min(l, len(phrases) - 1)
            if f > l:
                continue
            layout = sc["layout"] if sc["layout"] in LAYOUTS else "hero"
            icons = [s for s in sc["stickers"] if s["icon"] in ICONS][: LAYOUTS[layout]]
            used = {s["icon"] for s in icons}
            for fb in DEFAULT_ICONS:  # pad if the model returned too few
                if len(icons) >= LAYOUTS[layout]:
                    break
                if fb not in used:
                    icons.append({"icon": fb, "word": ""}); used.add(fb)
            icons = [{"icon": s["icon"], "word": norm_word(s.get("word", ""))} for s in icons]
            bubble = sc["bubble_text"].strip()
            btoks = [norm_word(w) for w in bubble.split() if norm_word(w)]
            # grounded: every bubble word must have been spoken (blocks invented numbers/claims)
            if not btoks or any(t.lower() not in spoken for t in btoks) or len(btoks) > 5:
                bubble = ""
            scenes.append({"first": f, "last": l, "layout": layout, "stickers": icons, "bubble": bubble,
                           "style": sc["bubble_style"] if sc["bubble_style"] in STYLES else "plain",
                           "brand_card": bool(sc["brand_card"])})
            cursor = l + 1
        if not scenes:
            return None
        if scenes[-1]["last"] < len(phrases) - 1:       # leftover phrases -> extend last scene
            scenes[-1]["last"] = len(phrases) - 1
        scenes[0]["first"] = 0
        for a, b in zip(scenes[:-1], scenes[1:]):       # close gaps
            a["last"] = b["first"] - 1 if a["last"] < b["first"] - 1 else a["last"]
        return {"source": "llm", "language": data.get("language", ""), "phrases": phrases, "scenes": scenes}
    except Exception:  # any malformed field -> fall back
        log.exception("llm plan did not validate")
        return None


# --------------------------------------------------------------------------------------------
# LLM planner
# --------------------------------------------------------------------------------------------
def llm_plan(tr: dict) -> dict | None:
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        log.info("no Anthropic credentials -> rule-based planner")
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(timeout=240, max_retries=2)
        payload = {k: tr[k] for k in ("duration", "speech_start", "speech_end", "pauses", "passes")}
        resp = client.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        )
        if resp.stop_reason in ("refusal", "max_tokens"):
            log.warning("llm stop_reason=%s -> rules", resp.stop_reason)
            return None
        text = next(b.text for b in resp.content if b.type == "text")
        return validate_llm(json.loads(text), tr)
    except Exception:
        log.exception("llm planner failed -> rules")
        return None


# --------------------------------------------------------------------------------------------
# rule-based planner (no network, always works)
# --------------------------------------------------------------------------------------------
DEFAULT_ICONS = ["heart", "star", "drop", "bottle", "jar", "tube", "dropper", "face", "spark", "shield", "check", "brush"]
CYCLE = ["hero", "pair", "row3", "burst", "row4", "pair", "equation"]
KEYWORD_ICONS = [
    (r"شعر|hair", "brush"), (r"بشر|skin|وش|face", "face"), (r"هدي|فري|مجان|free|gift", "gift"),
    (r"ستور|store|محل|صيدلي|فرع|shop|pharmac", "store"), (r"سيروم|serum", "dropper"), (r"كريم|مرطب|cream|moistur", "jar"),
    (r"غسول|wash|cleans", "washbottle"), (r"شمس|sun", "sunscreen"), (r"حبوب|acne|حب\b", "faceacne"),
    (r"جاف|جفاف|dry", "dryface"), (r"نوفمبر|ديسمبر|يناير|فبراير|مارس|أبريل|ابريل|مايو|يونيو|يوليو|أغسطس|اغسطس|سبتمبر|أكتوبر|اكتوبر|يوم|تاريخ|month|date|day", "calendar"),
    (r"وقت|ساعة|دقيق|time|hour", "clock"), (r"حماي|احمي|protect|safe", "shield"), (r"دكتور|طبيب|doctor|dr\b", "stethoscope"),
    (r"عيادة|clinic|تحليل|فحص", "clipboard"), (r"سؤال|question|ليه|لماذا|why", "qmark"), (r"تجرب|اختبار|test|lab", "microscope"),
    (r"منتج|product|عبوة", "bottle"), (r"عرض|خصم|offer|sale|discount", "burst"), (r"حب|قلب|love|care|عناي|اهتم", "heart"),
    (r"مكياج|makeup", "palette"), (r"شفاه|lip", "lipstick"), (r"عطر|perfume", "perfume"), (r"ماسك|mask", "sheetmask"),
    (r"احذر|تحذير|careful|warn", "warning"), (r"فيديو|video|شوف|watch", "play"),
]


def pick_icons(text: str, n: int, offset: int) -> list[dict]:
    found = []
    for pat, icon in KEYWORD_ICONS:
        m = re.search(pat, text, re.I)
        if m and icon not in [f[0] for f in found]:
            found.append((icon, m.start()))
    found.sort(key=lambda f: f[1])                   # spoken order
    icons = [f[0] for f in found][:n]
    i = offset
    while len(icons) < n:
        c = DEFAULT_ICONS[i % len(DEFAULT_ICONS)]
        if c not in icons:
            icons.append(c)
        i += 1
    return [{"icon": ic, "word": ""} for ic in icons]


def rule_phrases(tr: dict) -> list[list]:
    ps, segs = tr["pauses"], tr["passes"]["3.2"]
    out = []
    for s in segs:
        a, b = s["start"], s["end"]
        for pa, pb in ps:
            if pa <= a + 0.02 < pb:
                a = pb
            if pa < b - 0.02 <= pb:
                b = pa
        text = clean_text(s["text"])
        if text and b - a >= 0.4 and not any(h in text.lower() for h in ("subscribe", "اشتركوا")):
            out.append([round(a, 2), round(b, 2), text])
    return out


def mark_keys(text: str) -> str:
    toks = text.split(" ")
    cand = sorted((i for i, t in enumerate(toks) if len(norm_word(t)) >= 4 and norm_word(t).lower() not in STOP),
                  key=lambda i: -len(toks[i]))[:2]
    return " ".join(("*" + t) if i in cand else t for i, t in enumerate(toks))


def rule_plan(tr: dict) -> dict | None:
    phrases = rule_phrases(tr)
    if not phrases:
        return None
    phrases = [[a, b, mark_keys(t)] for a, b, t in phrases]
    scenes, cur = [], None
    for i, (a, b, _) in enumerate(phrases):
        if cur is None:
            cur = {"first": i, "last": i, "t0": a}
        else:
            cur["last"] = i
        if b - cur["t0"] >= 2.2 or i == len(phrases) - 1:
            scenes.append(cur); cur = None
    out = []
    for k, sc in enumerate(scenes):
        layout = CYCLE[k % len(CYCLE)]
        text = " ".join(phrases[j][2] for j in range(sc["first"], sc["last"] + 1)).replace("*", "")
        stickers = pick_icons(text, LAYOUTS[layout], k)
        first_phrase = phrases[sc["first"]][2]
        keys = [t.lstrip("*") for t in first_phrase.split(" ") if t.startswith("*")]
        bubble = " ".join(keys[:3]) or " ".join(tokens(first_phrase)[:3])
        latin = bool(re.search(r"[A-Za-z]{3,}", bubble))
        out.append({"first": sc["first"], "last": sc["last"], "layout": layout, "stickers": stickers, "bubble": bubble,
                    "style": "latin" if latin else ["plain", "pink", "yellow"][k % 3], "brand_card": False})
    return {"source": "rules", "language": "", "phrases": phrases, "scenes": out}


def plan(tr: dict) -> dict:
    p = llm_plan(tr) or rule_plan(tr)
    if not p:
        raise ValueError("no_speech")
    return p
