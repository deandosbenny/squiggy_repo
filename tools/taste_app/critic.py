"""Critic (roadmap S11): a local vision model reads an image against the owner's house style.

Model: qwen2.5vl:3b via a local Ollama server on 127.0.0.1:11434 (Qwen2.5-VL-3B, licence approved by the owner 2026-12-24).
The server runs with OLLAMA_KEEP_ALIVE=0, so the model unloads after each answer. Never run during a generation.

The critic is a FLAG only. It never changes a rating, a run, a sort or a selection: the owner makes every decision.

Three methods are kept so calibration can compare them:
  holistic_v1  one KEEP/REJECT verdict against the old pencil-only rules (kept for comparison)
  holistic_v2  one KEEP/REJECT verdict against the current house style
  checklist_v2 six yes/no questions, one per house rule; KEEP only if every rule passes
"""
import base64
import json
import urllib.request
from pathlib import Path

HOST = "http://127.0.0.1:11434"
MODEL = "qwen2.5vl:3b"

HOUSE_RULES = (
    "The owner's house style: black-and-white ink drawing on warm cream paper; a neighbourhood or street feel; "
    "one small interaction; a cat in the scene; no panels, frames, borders or speech bubbles; no franchise characters."
)
RUBRIC_V1 = (
    "You are checking one image against the owner's house rules. The rules: black-and-white graphite "
    "pencil drawing on cream paper only; no ink or pen look; no anime, manga, chibi, kawaii or cute styling; "
    "no coloured or digital-art look; no photo-realism; no text, frames or panels. "
    "Answer with exactly one word: KEEP if the image follows these rules and is a good drawing, "
    "or REJECT if it breaks a rule or is a poor drawing."
)
RUBRIC_V2 = (
    f"You are checking one image against the owner's house style. {HOUSE_RULES} "
    "Answer with exactly one word: KEEP if the image follows the house style and is a good drawing, "
    "or REJECT if it breaks a rule or is a poor drawing."
)
# (name, question, the answer that PASSES)
CHECKLIST = [
    ("black_and_white", "Is the image only black, white and grey, with no colour?", "yes"),
    ("cat", "Is there a cat in the picture?", "yes"),
    ("neighbourhood", "Does the picture show a neighbourhood or street, such as houses, steps, fences or a street?", "yes"),
    ("no_panel_frame", "Does the picture have a panel, frame, border, speech bubble or caption box?", "no"),
    ("no_franchise", "Is any character a cartoon of a well-known franchise character?", "no"),
    ("hand_drawn_ink", "Does it look like a hand-drawn ink sketch, not a photograph, 3D render or clean vector art?", "yes"),
]
# Narrower questions (checklist_v3): each asks about one visible thing, and a yes/no answer is only a reading of that thing.
CHECKLIST_V3 = [
    ("no_colour", "Is any part of the picture coloured, with a tint of blue, red, yellow, green or brown?", "no"),
    ("houses_present", "Are there houses or buildings drawn in the picture?", "yes"),
    ("no_border", "Is the drawing enclosed by a rectangular border, box or frame, or is there a speech bubble?", "no"),
    ("no_famous_character", "Is any figure a famous cartoon or comic character that people would recognise by name?", "no"),
    ("ink_lines", "Are the outlines drawn as lines of ink, not a photograph or a 3D render?", "yes"),
]
METHODS = ("holistic_v1", "holistic_v2", "checklist_v2", "checklist_v3")
# The flag shown on tiles checks rule breaks only (no cat is required in a generation).
RULE_FLAG_METHOD = "checklist_v3"


def describe(image: Path, prompt: str, max_tokens: int = 120, timeout: int = 300) -> str:
    payload = {
        "model": MODEL,
        "prompt": prompt,
        "images": [base64.b64encode(Path(image).read_bytes()).decode("ascii")],
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": 0},
    }
    req = urllib.request.Request(f"{HOST}/api/generate", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8")).get("response", "").strip()


def available() -> bool:
    try:
        with urllib.request.urlopen(f"{HOST}/api/tags", timeout=3) as resp:
            names = [m.get("name") for m in json.loads(resp.read().decode("utf-8")).get("models", [])]
        return MODEL in names
    except OSError:
        return False


def _word(text: str, options=("KEEP", "REJECT")):
    head = (text or "").strip().upper()
    for opt in options:
        if head.startswith(opt):
            return opt
    return None


def judge(image: Path, method: str) -> dict:
    """Run one method on one image. Returns verdict KEEP / REJECT / None (unreadable) and the detail."""
    if method in ("holistic_v1", "holistic_v2"):
        rubric = RUBRIC_V1 if method == "holistic_v1" else RUBRIC_V2
        raw = describe(image, rubric, max_tokens=8)
        verdict = _word(raw)
        return {"method": method, "verdict": verdict, "raw": raw[:80], "failed": []}
    if method in ("checklist_v2", "checklist_v3"):
        answers, failed = {}, []
        for name, question, passing in (CHECKLIST if method == "checklist_v2" else CHECKLIST_V3):
            raw = describe(image, f"{question} Answer with exactly one word: YES or NO.", max_tokens=4)
            word = _word(raw, ("YES", "NO"))
            answers[name] = word
            if word is None or word.lower() != passing:
                failed.append(name)
        if any(v is None for v in answers.values()):
            verdict = None
        else:
            verdict = "KEEP" if not failed else "REJECT"
        return {"method": method, "verdict": verdict, "failed": failed, "answers": answers}
    raise ValueError(f"unknown method {method}")
