"""Configuration, paths, and section definitions.

Everything site-specific lives in manager.config.json (not committed).
Everything structural (which folders are content, which labels to show)
lives here, so a new section is added in one place.
"""
import json
import os
import shutil
from pathlib import Path

MANAGER_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = MANAGER_DIR / "manager.config.json"
EXAMPLE_PATH = MANAGER_DIR / "manager.config.example.json"
STATE_DIR = Path(os.environ.get("DEANDOS_MANAGER_STATE",
                                Path.home() / ".local/state/deandos-manager"))

# Content sections: key -> folder (relative to the site root). Each folder holds
# one Markdown file per entry. Keys must match the Decap collection names.
SECTIONS = {
    "blog": "src/content/blog",
    "recipes": "src/content/recipes",
    "photos": "src/content/photos",
    "projects": "src/content/projects",
    "reading": "src/content/reading",
    "music": "src/content/music",
}
SECTION_LABELS = {
    "blog": "Blog", "recipes": "Recipes", "photos": "Photos", "projects": "Projects",
    "reading": "Reading", "music": "Music",
}
# Folder for each section's images (URL prefix /assets/img/<folder>/ after build).
SECTION_IMAGE_DIRS = {key: f"src/img/{key}" for key in SECTIONS}

# Image folders the media library scans (relative to the site root).
MEDIA_ROOT = "src/img"
# Folders whose images are referenced by content and data files.
REFERENCE_DIRS = ["src/content", "src/_data", "src/_includes", "src"]


def load_config():
    """Return the config dict, creating manager.config.json from the example if missing."""
    if not CONFIG_PATH.exists():
        shutil.copy(EXAMPLE_PATH, CONFIG_PATH)
    return json.loads(CONFIG_PATH.read_text())


def site_path(cfg):
    return Path(cfg["site_path"]).expanduser()


def node_env(cfg):
    """Environment with the Node.js bin folder first on PATH (Node is not on the default PATH)."""
    env = os.environ.copy()
    env["PATH"] = str(Path(cfg["node_bin_dir"]).expanduser()) + os.pathsep + env.get("PATH", "")
    return env
