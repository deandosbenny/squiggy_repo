"""Critic flags: a stored note from the local critic on one image. Flag only, never a decision.

Stored in taste/critic_flags.json, keyed by candidate key. A flag never changes a rating, a run, a sort or a selection.
A check runs only when memguard says it is safe (no generation active, enough free RAM).
"""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import critic
import generate
from deandos_manager import taste

FLAGS = taste.TASTE / "critic_flags.json"
MEMGUARD = Path.home() / ".local/bin/memguard"
LABELS = {
    "black_and_white": "not black-and-white",
    "cat": "no cat",
    "neighbourhood": "no neighbourhood setting",
    "no_panel_frame": "has a panel, frame or border",
    "no_franchise": "looks like a franchise character",
    "hand_drawn_ink": "does not look like a hand-drawn ink sketch",
}


def default_method() -> str:
    """The method that scored best on the fresh sample B in calibration; checklist_v2 until calibration is run."""
    try:
        chosen = json.loads((taste.TASTE / "critic_calibration.json").read_text(encoding="utf-8")).get("chosen_on_B")
    except (OSError, ValueError):
        chosen = None
    return chosen if chosen in critic.METHODS else "checklist_v2"


def flags() -> dict:
    try:
        return json.loads(FLAGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _memory_safe() -> bool:
    if not MEMGUARD.exists():
        return False
    return subprocess.run([str(MEMGUARD), "--check"], capture_output=True).returncode == 0


def check(key: str, method: str = "") -> dict:
    method = method or default_method()
    if method not in critic.METHODS:
        raise ValueError("unknown critic method")
    run, _, name = key.partition("/")
    if not (taste.RUN_NAME.match(run) and taste.PNG_NAME.match(name)):
        raise ValueError("unknown candidate")
    path = generate.CANDS / key
    if not path.exists():
        raise ValueError("unknown candidate")
    if not critic.available():
        return {"ok": False, "message": "The critic is not running."}
    if not _memory_safe():
        return {"ok": False, "message": "Not now: a generation is running or memory is low. Try again when idle."}
    result = critic.judge(path, method)
    verdict = result.get("verdict")
    flag = {"method": method, "verdict": verdict,
            "reasons": [LABELS.get(n, n) for n in result.get("failed", [])],
            "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    data = flags()
    data[key] = flag
    FLAGS.parent.mkdir(parents=True, exist_ok=True)
    FLAGS.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "message": "Critic flag saved (flag only; your decision stands).", "flag": flag}


def attach(files: list) -> None:
    stored = flags()
    for f in files:
        if f.get("key") in stored:
            f["critic_flag"] = stored[f["key"]]
