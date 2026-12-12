"""Run: python3 -m tests.test_planner   (from glow-app/server). No network, no API key needed."""
import json
from app import planner, scenegen

TR = {"duration": 20.0, "speech_start": 0.3, "speech_end": 12.0, "pauses": [], "passes": {"3.2": []}}


def answer(**over):
    base = {
        "language": "ar",
        "phrases": [
            {"start": 0.3, "end": 2.0, "text": "اشتري *قطعتين وخدي *التالتة فري"},
            {"start": 2.1, "end": 5.5, "text": "منتجات *أفريكانا في Glow_Cosmetics_Store"},
            {"start": 5.6, "end": 30.0, "text": "العرض متاح لحد آخر الشهر"},        # end beyond speech_end -> clamped
        ],
        "scenes": [
            {"first_phrase": 0, "last_phrase": 0, "layout": "equation", "stickers": [
                {"icon": "bottle", "word": ""}, {"icon": "tube", "word": "قطعتين"}, {"icon": "gift", "word": "فري"}],
             "bubble_text": "اشتري *قطعتين", "bubble_style": "plain", "brand_card": False},
            {"first_phrase": 1, "last_phrase": 2, "layout": "hero", "stickers": [{"icon": "store", "word": ""}],
             "bubble_text": "خصم 70 في المية", "bubble_style": "pink", "brand_card": True},   # invented claim
        ],
    }
    base.update(over)
    return base


def test_valid_and_grounded():
    p = planner.validate_llm(answer(), TR)
    assert p and p["source"] == "llm"
    assert len(p["phrases"]) == 3 and p["phrases"][2][1] <= 12.2, "end must be clamped to speech_end"
    assert "Glow Cosmetics Store" in p["phrases"][1][2], "underscored names become NBSP names"
    assert p["scenes"][0]["bubble"] == "اشتري *قطعتين"
    assert p["scenes"][1]["bubble"] == "", "bubble with words he never said (70) must be dropped"
    assert p["scenes"][-1]["last"] == 2


def test_bad_icons_and_counts_are_repaired():
    a = answer()
    a["scenes"][0]["stickers"] = [{"icon": "not_an_icon", "word": ""}]
    p = planner.validate_llm(a, TR)
    assert len(p["scenes"][0]["stickers"]) == planner.LAYOUTS["equation"]
    assert all(s["icon"] in planner.ICONS for s in p["scenes"][0]["stickers"])


def test_garbage_falls_back():
    assert planner.validate_llm({"nope": 1}, TR) is None
    assert planner.validate_llm(answer(phrases=[]), TR) is None


def test_scenegen_runs():
    p = planner.validate_llm(answer(), TR)
    words, phrases, i = [], [], 0
    for pi, (a, b, t) in enumerate(p["phrases"]):
        toks = t.split(" ")
        for k, tok in enumerate(toks):
            words.append({"i": i, "p": pi, "text": tok.lstrip("*"), "start": a + (b - a) * k / len(toks), "end": a + (b - a) * (k + 1) / len(toks), "key": tok.startswith("*")}); i += 1
        phrases.append({"p": pi, "start": a, "end": b})
    js, dur, outro = scenegen.generate(p, {"words": words, "phrases": phrases})
    assert "glowScene(" in js and "finish(" in js and dur > outro > 0
    assert "logo" in js  # brand card scene
    assert json.dumps("خصم") not in js


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
