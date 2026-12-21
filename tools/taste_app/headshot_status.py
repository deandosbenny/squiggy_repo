"""Headshot training monitor data for Squiggy's Training section.

Read-only. Summarises the img2img headshot ladder runner's live state
(~/.local/state/squiggy-headshot.json + .log), the ladder specs in the owner's
private likeness folder, and every finished ladder candidate in the benchmark
folder joined with the owner's Curate ratings/notes. Nothing here generates,
starts, or stops anything.
"""
import json
import re
import time
from pathlib import Path

STATE = Path.home() / ".local/state"
PROGRESS = STATE / "squiggy-headshot.json"
LOG = STATE / "squiggy-headshot.log"
PRIV = Path.home() / "Documents/Deandos/private-likeness"
BENCH = Path.home() / "Documents/Deandos/benchmark"

STALE_AFTER_S = 360

_LOG_LINE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} (started:|not started:|\[|done:|stopped|stop requested|dry run:)")

TRAINING_NOTES = [
    {"title": "How to rate ladder candidates", "open": True, "bullets": [
        "Rate in Curate as usual. Mark 👍 only if BOTH are true: recognisably the owner, and friendly (big closed-mouth smile, relaxed eyes, not scary).",
        "Add a note for anything that looks off (aged lines, wrong features, cap, smile) — the note appears next to its settings in the table above.",
        "Portrait images are made only from the owner's own photos (img2img), never invented from text.",
    ]},
    {"title": "Ladder v1 (2026-12-20): what we learned", "bullets": [
        "Strength 0.35 was closest; 0.50 and 0.65 drifted away from the reference face (all thumbs-down).",
        "Even the three thumbs-up 0.35 images looked older than the owner, with smile lines and face details that are not the owner's features.",
        "Best single v1 candidate: source 054, strength 0.35, seed 42.",
    ]},
    {"title": "Ladder v2 changes", "bullets": [
        "Strengths bracket the v1 winner: 0.25 / 0.35 / 0.45, same seeds (11, 42) and sources for comparability.",
        "Gentler hand-finish for faces: grain 11 -> 3.5, wobble 1.4 -> 0.6 (the standard finish etched skin texture into aged-looking lines).",
        "Prompt drops 'eyes softly crinkled' and asks for a smooth youthful unlined face; negative adds wrinkles, smile lines, crow's feet, aged/weathered skin.",
        "Tighter init2 crops remove forearms and the tattoo edge from the source cutouts.",
    ]},
    {"title": "Ladder v2 outcome (owner-rated 2026-12-21)", "bullets": [
        "One thumbs-up of 12: source 054, strength 0.25, seed 42 (run 20261221T004505). The other 11 were left unrated, not rejected.",
        "Winner note: closer, but the owner has softer, more feminine features than the male variants made so far; no chin dimple (the model invented one); strange hair on one side.",
        "No aging complaints this time — the gentle finish and unlined-face wording fixed the v1 problem. Cap still tan at low strength; smile still small.",
    ]},
    {"title": "Ladder v3 changes", "bullets": [
        "Prompt now asks for soft feminine features, a gentle rounded face and soft jawline, a smooth chin with no dimple, neat smooth hair on both sides (no flyaways), and a clean plain background with nothing behind the shoulders.",
        "Negative adds: chin dimple/cleft/crease, flyaway and wispy hair, pillow/bedding/crumpled fabric, tan/beige caps, heavy jaw and rugged features.",
        "Strengths shifted down to bracket the v2 winner: 0.20 / 0.28 / 0.36. Sources, seeds (42/11), init crops and gentle finish unchanged, so v3 vs v2 is a clean comparison.",
        "No pixel cleanup of the source crops in v3 (the pillow overlaps hair and skin); if the v3 winner still shows it, that gets a gated cleanup pass next iteration.",
    ]},
    {"title": "Ladder v3 outcome (owner-rated 2026-12-21)", "bullets": [
        "One thumbs-up: 055 / strength 0.20 / seed 42 (run 20261221T012504) — 'very close match, continue iterating based on this image'.",
        "Both 054 / 0.20 candidates carry the same close-match note (left unrated). All 0.28 and 0.36 candidates were thumbs-down.",
        "Across v1-v3 the lowest tested strength keeps winning (0.35 -> 0.25 -> 0.20), and seed 42 won in both v2 and v3.",
        "Agent spot-checks: chin dimple essentially gone and softness improved in v3; pillow blob behind a shoulder and the tan cap persist in all 12 at <=0.36.",
    ]},
    {"title": "Ladder v4 changes", "bullets": [
        "Two branches, same strengths/seeds: (a) photo-init control from source 054, (b) refine from the v3 winner image itself as the init ('iterate based on this image').",
        "Strengths move down to bracket the winners: 0.14 / 0.20 / 0.25. Prompt, negatives and gentle finish are identical to v3, so branch and strength effects are cleanly comparable.",
        "After the owner picks a v4 winner, it gets exported to the website portrait slot (webp + responsive sizes, verified in the site frame).",
        "Full prompt-system analysis and roadmap: Documents/Deandos/Share/SQUIGGY-PROMPT-ROADMAP-2026-12-21.md (185 ratings / 107 notes across all Squiggy images).",
    ]},
    {"title": "Website headshot chosen (2026-12-21)", "bullets": [
        "Owner picked v3 source 054 / strength 0.20 / seed 42 (run 20261221T011520) as the website headshot for now; ladder v4 did not beat it in the owner's judgment.",
        "Exported the same day to the NEW site (~/deandos-openpeeps, OpenPeeps redesign): 512x560 candidate resized to 1000x1100 webp (58 KB) replacing src/img/ui/me.webp (the photo-derived B&W portrait; original backed up in Documents/Deandos/Share/me-openpeeps-original-bw.webp). about.json alt is 'Portrait of Deandos', dims 1000x1100.",
        "The new site's .frame img already uses object-fit: cover with centre-top position in a 4/5 frame, so no CSS change was needed there. Verified in-browser on the 8083 preview: natural proportions, no console errors. (An initial export to the OLD ~/deandos-project was fully reverted the same day from Share backups.)",
        "All remaining website-asset work targets ~/deandos-openpeeps only. Completion roadmap: Documents/Deandos/Share/WEBSITE-ASSETS-COMPLETION-ROADMAP-2026-12-21.md (to be written under the new-site target).",
    ]},
    {"title": "Watch items", "bullets": [
        "Cap: sources show a tan cap; the target is a plain black cap worn backwards with no lettering. At low strength the source colour may persist — judge it in the candidates.",
        "Smile: at 0.25 the expression may stay smaller than the big closed-mouth smile target; higher strengths enlarge it but drift the likeness. That trade-off is what the ladder is for.",
        "A faint pillow patch in the source crop should soften away in the img2img pass.",
    ]},
    {"title": "Operations lessons", "bullets": [
        "One generator job at a time, always. On 2026-12-21 a duplicate ladder overlapped the original and the machine hit global OOM (the local llama server was killed).",
        "Check this monitor (or the progress file) before starting anything — never start a second instance of a running job.",
        "If a run dies partway, resume with a resume spec for the remaining source instead of restarting everything (see headshot-ladder-v2-resume055.json).",
        "Clean stop: touch ~/.local/state/squiggy-headshot.stop (the current image finishes, then the runner stops).",
    ]},
    {"title": "Sources and privacy", "bullets": [
        "Primary sources: ref-054 and ref-055 (closed-mouth smile, cap backwards). ref-062 is a smile-strength reference only, never an img2img source.",
        "Reference photos and crops live in the owner-only private-likeness folder (700/600), never in git or agent files.",
        "Public alt text stays 'Portrait of Deandos'. No text or lettering in generated images.",
    ]},
]


def relevant_lines(text, limit=30):
    """Runner log lines only — drops sd-cli progress/model-loading spam."""
    return [ln for ln in text.splitlines() if _LOG_LINE.match(ln)][-limit:]


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _group_name(meta):
    ctx = str(meta.get("context") or "")
    prefix = "Headshot ladder "
    if ctx.startswith(prefix):
        name = ctx[len(prefix):].split(":", 1)[0].strip()
        if name:
            return name
    return "headshot-ladder"


def collect_specs(priv_dir=PRIV):
    specs = []
    for path in sorted(Path(priv_dir).glob("headshot-ladder*.json")):
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        specs.append({
            "name": data.get("name") or path.stem,
            "file": path.name,
            "sources": data.get("sources") or [],
            "strengths": data.get("strengths") or [],
            "seeds": data.get("seeds") or [],
            "size": data.get("size"),
            "finish": data.get("finish") or {},
        })
    return specs


def collect_candidates(bench_dir=BENCH, ratings=None, notes=None):
    ratings = ratings or {}
    notes = notes or {}
    groups = {}
    bench = Path(bench_dir)
    if bench.is_dir():
        for prompt_path in sorted(bench.glob("*/prompt.json")):
            meta = _read_json(prompt_path)
            if not isinstance(meta, dict) or not isinstance(meta.get("ladder"), dict):
                continue
            run = prompt_path.parent.name
            key = f"{run}/candidate-00.png"
            lad = meta["ladder"]
            groups.setdefault(_group_name(meta), []).append({
                "run": run,
                "image_key": key,
                "source": lad.get("source"),
                "strength": lad.get("strength"),
                "seed": lad.get("seed"),
                "finish": meta.get("finish") or {},
                "elapsed_s": meta.get("elapsed_s"),
                "rating": int(ratings.get(key, 0) or 0),
                "note": str(notes.get(key, "") or ""),
            })
    return [{"group": name, "candidates": sorted(rows, key=lambda r: r["run"])}
            for name, rows in sorted(groups.items())]


def build_status(progress_path=PROGRESS, log_path=LOG, priv_dir=PRIV, bench_dir=BENCH,
                 ratings=None, notes=None, now=None):
    now = time.time() if now is None else now
    progress = _read_json(progress_path)
    if not isinstance(progress, dict):
        progress = {}
    try:
        mtime = Path(progress_path).stat().st_mtime
    except OSError:
        mtime = None
    state = str(progress.get("state") or "idle")
    done = int(progress.get("done") or 0)
    failed = int(progress.get("failed") or 0)
    total = int(progress.get("total") or 0)
    started = progress.get("started")
    elapsed = None
    if isinstance(started, (int, float)) and started > 0:
        elapsed = max(0, int(now - started))
    eta = None
    if state == "running" and done > 0 and elapsed:
        eta = round(elapsed / done * max(total - done - failed, 0))
    finished = done + failed
    percent = round(100 * finished / total) if total else 0
    try:
        log_text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        log_text = ""
    groups = collect_candidates(bench_dir, ratings, notes)
    return {
        "state": state,
        "done": done,
        "failed": failed,
        "total": total,
        "percent": percent,
        "current": progress.get("current") if isinstance(progress.get("current"), dict) else None,
        "started": started,
        "elapsed_s": elapsed,
        "eta_s": eta,
        "stale": bool(state == "running" and mtime is not None and now - mtime > STALE_AFTER_S),
        "progress_mtime": mtime,
        "specs": collect_specs(priv_dir),
        "groups": groups,
        "candidate_count": sum(len(g["candidates"]) for g in groups),
        "log": relevant_lines(log_text),
        "notes": TRAINING_NOTES,
    }


def load_status(ratings=None, notes=None):
    return build_status(ratings=ratings, notes=notes)
