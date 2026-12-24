"""Feature capture (roadmap R2): note or crop what the owner likes in a favourite.

A capture is saved to References (the Provided Context library) with its source:
the candidate it came from, the marked area as fractions of that image (or None for
the whole image), and the owner's note. Captures are made from the Refine parent;
the source image is never moved or changed.
"""
from deandos_manager import taste


def create(key: str, crop=None, note: str = "") -> dict:
    note = " ".join(str(note or "").split())[:500]
    if crop is None and not note:
        raise ValueError("add a note about what you like, or mark an area of the image")
    result = taste.add_feature_to_provided(str(key or ""), crop=crop, note=note)
    return {"ok": True, "message": result["message"], "ref_key": result["key"],
            "source": str(key), "crop": crop, "note": note}


def list_for_parent(parent_run: str) -> list:
    """Feature captures taken from one run's images, newest first."""
    if not taste.RUN_NAME.match(str(parent_run or "")):
        return []
    rows = []
    for ref_key, meta in taste.provided_index().items():
        if meta.get("source") != "feature-capture":
            continue
        original = str(meta.get("original", ""))
        if original.partition("/")[0] != parent_run:
            continue
        rows.append({"ref_key": ref_key, "original": original, "crop": meta.get("crop"),
                     "note": meta.get("note", ""), "added": meta.get("added", ""),
                     "url": f"/api/taste/image?kind=ref&key={ref_key}"})
    return sorted(rows, key=lambda r: r["added"], reverse=True)
