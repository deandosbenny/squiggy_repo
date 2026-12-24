"""Refine v1 (roadmap R1): make new versions of one favourite image, as a family tree.

Children are img2img generations from the parent (`--init-img` + `--strength`) through the
normal one-job-at-a-time generator. Each child records its parent, strength, seed and prompt.
Keep saves a child to References (Provided Context). Discard hides it in this view only.
Nothing is trained and nothing is deleted. Refine never changes ratings except when the
owner presses thumbs up/down on a child tile.
"""
import json
import re
import threading
import time
from pathlib import Path

import feature_capture
import generate
from deandos_manager import taste

STATE = taste.TASTE / "refine_state.json"
BANDS = {"identity": (0.20, 0.35), "style": (0.35, 0.55), "subject": (0.55, 0.70)}
MAX_CHILDREN = 12

_lock = threading.Lock()
_queue = {"running": False, "parent": "", "band": "", "planned": [], "started": [], "current": "", "message": ""}


def plan_strengths(band: str, count: int) -> list:
    """Evenly spaced strengths across a band, endpoints included (one child: the band midpoint)."""
    if band not in BANDS:
        raise ValueError("choose a strength band: identity, style or subject")
    if not isinstance(count, int) or isinstance(count, bool) or not (1 <= count <= MAX_CHILDREN):
        raise ValueError(f"children to make must be between 1 and {MAX_CHILDREN}")
    lo, hi = BANDS[band]
    if count == 1:
        return [round((lo + hi) / 2, 2)]
    return [round(lo + (hi - lo) * i / (count - 1), 2) for i in range(count)]


def _load_state() -> dict:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"hidden": list(data.get("hidden", [])),
            "kept": dict(data.get("kept", {})),
            "last_queue": data.get("last_queue", {})}


def _save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


def _meta(run: str) -> dict:
    try:
        return json.loads((generate.CANDS / run / "prompt.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _scene_for(parent_run: str, change: str) -> str:
    """Scene text for a child: the parent's scene plus the owner's one-line change.

    A parent whose recorded scene is a run ID (accepted by older versions) falls back to the
    change text, or a plain same-subject line. The generator's guards still apply.
    """
    context = " ".join(str(_meta(parent_run).get("context", "")).split())
    change = " ".join(str(change or "").split())[:200]
    if context and not generate.RUN_ID.search(context):
        return f"{context}, {change}" if change else context
    return change or "the same subject"


def _size_for(parent_run: str) -> str:
    size = str(_meta(parent_run).get("size") or "384")
    try:
        generate._target_dims(size)
        return size
    except ValueError:
        return "384"


def favourites() -> list:
    """Liked, non-blank images that can be a Refine parent (newest first)."""
    out = []
    for run in taste.runs():
        for f in run["files"]:
            if f.get("rating", 0) > 0 and not f.get("blank") and f["key"].endswith("candidate-00.png"):
                meta = _meta(run["run"])
                out.append({"key": f["key"], "run": run["run"], "context": run.get("context", ""),
                            "seed": meta.get("seed_used", meta.get("seed")), "size": meta.get("size", ""),
                            "url": f"/api/taste/image?kind=cand&key={f['key']}"})
                break
    return out


def tree(parent_run: str, show_hidden: bool = False) -> list:
    """Children of one parent, oldest first, each linked to the parent with its strength and seed."""
    if not taste.RUN_NAME.match(str(parent_run or "")):
        raise ValueError("choose a parent run")
    state = _load_state()
    hidden = set(state["hidden"])
    kept = state["kept"]
    out = []
    if not generate.CANDS.exists():
        return out
    for folder in sorted(generate.CANDS.iterdir()):
        if not (folder.is_dir() and taste.RUN_NAME.match(folder.name)):
            continue
        meta = _meta(folder.name)
        if meta.get("parent_run") != parent_run:
            continue
        cand = folder / "candidate-00.png"
        key = f"{folder.name}/candidate-00.png"
        is_hidden = key in hidden
        if is_hidden and not show_hidden:
            continue
        out.append({"key": key, "run": folder.name,
                    "url": f"/api/taste/image?kind=cand&key={key}" if cand.exists() else "",
                    "exists": cand.exists(),
                    "strength": meta.get("strength"), "seed": meta.get("seed_used", meta.get("seed")),
                    "change": meta.get("refine_change", ""), "ok": meta.get("ok"),
                    "hidden": is_hidden, "kept_ref": kept.get(key, "")})
    return out


def queue_status() -> dict:
    with _lock:
        live = dict(_queue)
    gen = generate.status()
    return {"queue": live, "generation": {"state": gen.get("state"), "run": gen.get("run"),
                                           "message": gen.get("message", "")}}


def _work(parent_key: str, parent_run: str, scene: str, size: str, steps: int,
          strengths: list, change: str) -> None:
    parent_path = generate.CANDS / parent_key
    try:
        for strength in strengths:
            while generate.status().get("state") == "running":
                time.sleep(2)
            with _lock:
                _queue["message"] = f"Making child at strength {strength:.2f}…"
            res = generate.start(scene, size=size, steps=steps, include_cat=False, seed=None,
                                 source="refine", batch=parent_run,
                                 init_img=str(parent_path), strength=strength,
                                 parent_run=parent_run, parent_key=parent_key, refine_change=change)
            child = res["run"]
            with _lock:
                _queue["current"] = child
                _queue["started"].append(child)
                _queue["message"] = f"Child {child} running at strength {strength:.2f}…"
            while generate.status().get("state") == "running":
                time.sleep(2)
            st = generate.status()
            if st.get("state") == "failed":
                with _lock:
                    _queue["message"] = f"Child {child} failed: {st.get('message', '')}"
                break
        else:
            with _lock:
                _queue["message"] = "Refine batch finished. Rate, keep or discard the children below."
    except Exception as exc:  # queue worker: record the reason, never die silently
        with _lock:
            _queue["message"] = f"Refine stopped: {exc}"
    finally:
        with _lock:
            _queue["running"] = False
            _queue["current"] = ""
            snapshot = dict(_queue)
        state = _load_state()
        state["last_queue"] = snapshot
        _save_state(state)


def start_refine(parent_key: str, band: str, count: int, change: str = "") -> dict:
    strengths = plan_strengths(band, count)
    run, _, name = str(parent_key or "").partition("/")
    if not (taste.RUN_NAME.match(run) and taste.PNG_NAME.match(name)):
        raise ValueError("choose a favourite image first")
    path = generate.CANDS / parent_key
    if not path.exists():
        raise ValueError("that parent image is not on disk")
    if taste._is_blank(path, _meta(run)):
        raise ValueError("that parent image is blank or failed, so it cannot be refined")
    scene = _scene_for(run, change)
    generate.build_prompt(scene, False)  # guards (names, run IDs, avoid words) before anything starts
    with _lock:
        if _queue["running"]:
            raise ValueError("A refine batch is already running. Wait for it to finish.")
        _queue.update(running=True, parent=run, band=band, planned=strengths,
                      started=[], current="", message="Queued…")
    threading.Thread(target=_work, args=(parent_key, run, scene, _size_for(run),
                                         _steps_default(), strengths, " ".join(str(change or "").split())),
                     daemon=True).start()
    return {"ok": True, "message": f"Making {count} children at strengths {', '.join(f'{s:.2f}' for s in strengths)} "
                                   f"(band {band}). They run one at a time.",
            "parent": run, "band": band, "strengths": strengths}


def _steps_default() -> int:
    import app_settings
    return app_settings.get()["default_steps"]


def _child_key(key: str) -> str:
    run, _, name = str(key or "").partition("/")
    if not (taste.RUN_NAME.match(run) and taste.PNG_NAME.match(name)):
        raise ValueError("unknown child image")
    if not _meta(run).get("parent_run"):
        raise ValueError("that image is not a refine child")
    if not (generate.CANDS / key).exists():
        raise ValueError("unknown child image")
    return key


def keep_child(key: str) -> dict:
    key = _child_key(key)
    state = _load_state()
    if key in state["kept"]:
        return {"ok": True, "message": "Already kept in References.", "ref_key": state["kept"][key]}
    result = taste.add_candidate_to_provided(key)
    state["kept"][key] = result["key"]
    state["hidden"] = [k for k in state["hidden"] if k != key]
    _save_state(state)
    return {"ok": True, "message": result["message"], "ref_key": result["key"]}


def set_hidden(key: str, hidden: bool) -> dict:
    key = _child_key(key)
    state = _load_state()
    current = list(state["hidden"])
    if hidden and key not in current:
        current.append(key)
    if not hidden:
        current = [k for k in current if k != key]
    state["hidden"] = current
    _save_state(state)
    return {"ok": True, "message": "Hidden in this view (nothing deleted)." if hidden else "Shown again."}


def status(parent_run: str = "", show_hidden: bool = False) -> dict:
    favs = favourites()
    parent = parent_run or (favs[0]["run"] if favs else "")
    return {"favourites": favs, "parent": parent,
            "children": tree(parent, show_hidden) if parent else [],
            "captures": feature_capture.list_for_parent(parent) if parent else [],
            "bands": {k: {"min": v[0], "max": v[1]} for k, v in BANDS.items()},
            "queue": queue_status(),
            "last_queue": _load_state().get("last_queue", {})}
