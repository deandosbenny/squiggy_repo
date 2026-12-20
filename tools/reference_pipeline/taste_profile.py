"""Build the taste profile from the clusters and captions.

Two outputs:
  <REF>/taste/taste-profile.json   private: clusters with example file names, keywords, ratings
  deandos-manager/tools/reference_pipeline/profile_params.json   public-safe: numbers only

profile_params.json holds generator settings (line density, ink contrast, fill share, aspect and
keyword seeds). It has no file names, captions, or images, so it can be committed.

Keyword seeds come from the machine captions (qwen2.5vl). They are guesses and marked as such.
"""
import json
from collections import Counter
from pathlib import Path

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
TASTE = REF / "taste"
PARAMS = Path(__file__).with_name("profile_params.json")
STOP_WORDS = {"black", "white", "background", "neutral", "image", "figure", "figures", "scene", "mood"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def keyword_counts(captions, files):
    words = Counter()
    for f in files:
        for w in captions.get(f, {}).get("keywords", []):
            if w not in STOP_WORDS:
                words[w] += 1
    return words


def build():
    clusters = load(TASTE / "clusters.json")
    caps = {}
    if (TASTE / "captions.jsonl").exists():
        for line in (TASTE / "captions.jsonl").read_text(encoding="utf-8").split("\n"):
            if line.strip():
                row = json.loads(line)
                caps[row["file"]] = row
    profile_clusters = []
    for c in clusters["clusters"]:
        members = c["examples"]
        kws = keyword_counts(caps, members)
        profile_clusters.append({
            "id": c["id"], "size": c["size"], "relations": c["relations"], "comic_share": c["comic_share"],
            "median": c["median"], "keywords": [w for w, _ in kws.most_common(6)],
            "examples": members, "sheet": c["sheet"], "rating": None,
        })
    private = {"source": "clusters.json (threshold %s, %s references)" % (clusters["threshold"], clusters["count"]),
               "keyword_source": "machine captions (qwen2.5vl:3b); guesses", "clusters": profile_clusters}
    (TASTE / "taste-profile.json").write_text(json.dumps(private, indent=2), encoding="utf-8")

    # numbers only, safe to commit
    medians = {k: [] for k in ("lightness_mean", "contrast", "edge_density", "aspect")}
    weights = []
    for c in profile_clusters:
        weights.append(c["size"])
        for k in medians:
            medians[k].append(c["median"][k])
    def wavg(key):
        return round(sum(v * w for v, w in zip(medians[key], weights)) / sum(weights), 3)
    public = {
        "about": "Generator settings derived from the owner's black-and-white reference sample. No images, names, captions, or keywords from the archive.",
        "references": clusters["count"],
        "line_density": wavg("edge_density"),
        "ink_contrast": wavg("contrast"),
        "mid_tone_lightness": wavg("lightness_mean"),
        "typical_aspect": wavg("aspect"),
        "clusters": [{"id": c["id"], "size": c["size"], "line_density": c["median"]["edge_density"],
                      "ink_contrast": c["median"]["contrast"], "lightness": c["median"]["lightness_mean"],
                      "aspect": c["median"]["aspect"]}
                     for c in profile_clusters],
    }
    PARAMS.write_text(json.dumps(public, indent=2), encoding="utf-8")
    return private, public


if __name__ == "__main__":
    private, public = build()
    print("profile written:", len(private["clusters"]), "clusters")
    print("line density", public["line_density"], "contrast", public["ink_contrast"], "lightness", public["mid_tone_lightness"])
