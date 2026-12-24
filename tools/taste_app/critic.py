"""Critic (roadmap S11): a local vision model reads an image and answers in plain language.

Model: qwen2.5vl:3b via a local Ollama server on 127.0.0.1:11434 (Qwen2.5-VL-3B, owner-approved licence check 2026-12-24).
The server runs with OLLAMA_KEEP_ALIVE=0, so the model unloads after each answer. Never run while a generation is active.
"""
import base64
import json
import urllib.request
from pathlib import Path

HOST = "http://127.0.0.1:11434"
MODEL = "qwen2.5vl:3b"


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
