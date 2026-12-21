"""Run asset_qa over the finished website-batch outputs and compare with the manual dispositions."""
import json, re, sys, urllib.request as u
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_spec as a, asset_qa as q, corrected_batch as cb

BASE = Path.home() / "Documents/Deandos/benchmark"
MAP = {"done": True}

def expected_word(entry):
    m = re.search(r'spelling exactly "([^"]+)"', entry["context"])
    return m.group(1) if m else None

def main():
    job = json.load(u.urlopen(f"http://127.0.0.1:8799/api/bulk/job?id={cb.WEBSITE_BATCH}"))["job"]
    entries = {e["id"]: e for e in a.load()}
    rows = []
    for it in job["items"]:
        m = re.match(r"^\[([A-Z]\d*-\d+)\]", it.get("label") or "")
        if not m or it["status"] != "done" or not it.get("run"):
            continue
        aid = m.group(1)
        spec = a.spec_for(entries[aid])
        path = BASE / it["run"] / "candidate-00.png"
        ew = expected_word(entries[aid]) if spec["class"] in ("wordmark", "logo") else None
        meas = q.measure(path, target_aspect=spec["aspect"], expected_word=ew,
                         seam=spec["class"] in ("pattern", "strip"))
        v, why = q.verdict(spec["class"], meas, ew)
        manual = cb.DISPOSITION.get(aid, ("pending", ""))[0]
        rows.append((aid, spec["class"], v, why, manual))
    same = {"pattern-route": {"pass", "salvage"}, "regenerate-rect": {"regenerate"}, "salvage": {"salvage", "pass"},
            "review": {"review"}}
    decided = [r for r in rows if r[4] != "pending"]
    agree = sum(1 for r in decided if r[2] == r[4] or r[2] in same.get(r[4], set()))
    for r in rows:
        ok = r[2] == r[4] or r[2] in same.get(r[4], set())
        flag = "" if ok or r[4] == "pending" else "  <-- differs"
        print(f"{r[0]:6} {r[1]:9} auto={r[2]:10} manual={r[4]:12} {r[3][:60]}{flag}")
    print(f"\ncompared {len(decided)} decided assets; agreement {agree}/{len(decided)}; pending in manual table: {len(rows)-len(decided)}")
main()
