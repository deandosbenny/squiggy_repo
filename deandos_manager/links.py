"""Links hub: read, validate, save, and health-check the links in src/_data/links.json.

Each item: label, url (http or https only), note (optional), rel ("", "nofollow", or
"sponsored nofollow" style values from RELS). Health results are kept in the manager's
state folder, not in the site repo, so routine checks never create commits.
"""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .config import STATE_DIR, site_path

LINKS_FILE = "src/_data/links.json"
RELS = {"", "nofollow", "sponsored nofollow"}
HEALTH_FILE = STATE_DIR / "link_health.json"


def load(site):
    return json.loads((site / LINKS_FILE).read_text(encoding="utf-8"))


def _key(url: str) -> str:
    p = urlsplit(url.strip())
    return (p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")).lower()


def validate(data: dict) -> list[str]:
    errors = []
    if not isinstance(data.get("groups"), list):
        return ["The hub needs a list of groups."]
    seen = {}
    titles = set()
    for gi, group in enumerate(data["groups"], 1):
        title = (group.get("title") or "").strip()
        if not title:
            errors.append(f"Group {gi} needs a title.")
        elif title.lower() in titles:
            errors.append(f"Group title '{title}' is used twice.")
        titles.add(title.lower())
        for item in group.get("items", []):
            label = (item.get("label") or "").strip()
            url = (item.get("url") or "").strip()
            rel = (item.get("rel") or "").strip()
            if not label or len(label) > 80:
                errors.append(f"'{label or '(no label)'}' needs a label of 1 to 80 characters.")
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                errors.append(f"'{label}': the address must start with https:// (got '{url}').")
            if rel not in RELS:
                errors.append(f"'{label}': unknown link attribute '{rel}'.")
            if len(item.get("note") or "") > 160:
                errors.append(f"'{label}': the note is longer than 160 characters.")
            key = _key(url) if url else ""
            if key:
                if key in seen:
                    errors.append(f"'{label}' repeats the address already listed as '{seen[key]}'.")
                seen[key] = label
    return errors


def save(site, data: dict):
    errors = validate(data)
    if errors:
        return {"ok": False, "message": "Not saved. " + " ".join(errors), "errors": errors}
    clean = {"intro": (data.get("intro") or "").strip(), "groups": []}
    for group in data["groups"]:
        items = []
        for item in group.get("items", []):
            row = {"label": item["label"].strip(), "url": item["url"].strip()}
            if (item.get("note") or "").strip():
                row["note"] = item["note"].strip()
            if (item.get("rel") or "").strip():
                row["rel"] = item["rel"].strip()
            items.append(row)
        clean["groups"].append({"title": group["title"].strip(), "items": items})
    (site / LINKS_FILE).write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ok": True, "message": "Links saved to the site files. Publish when you are ready."}


def _probe(url: str, method_args):
    p = subprocess.run(
        ["curl", "-sL", "-m", "10", *method_args, "-o", "/dev/null", "-w", "%{http_code} %{url_effective}", url],
        capture_output=True, text=True,
    )
    parts = (p.stdout or "0 ").split(" ", 1)
    status = int(parts[0]) if parts[0].isdigit() else 0
    final = parts[1].strip() if len(parts) > 1 else url
    return status, final


def _check_one(url: str):
    # HEAD is quick, but some sites answer HEAD with an error that GET does not give.
    status, final = _probe(url, ["-I"])
    if status == 0 or status >= 400:
        status, final = _probe(url, ["-r", "0-2048"])
    return {"url": url, "status": status, "final_url": final,
            "ok": 200 <= status < 400, "moved": _key(final) != _key(url) and 200 <= status < 400}


def check_health(site) -> dict:
    data = load(site)
    urls = sorted({item["url"] for g in data["groups"] for item in g.get("items", [])})
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_check_one, urls))
    report = {"checked": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "results": results}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    HEALTH_FILE.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def last_health():
    return json.loads(HEALTH_FILE.read_text(encoding="utf-8")) if HEALTH_FILE.exists() else None
