"""Deandos Manager package.

Module map (read in this order):
  config.py       paths, section definitions, configuration loading
  content.py      reads content entries (frontmatter + body) and flags problems
  services.py     starts/stops the Decap editor proxy and the preview server
  docx_import.py  converts a Google Doc (.docx) into a draft entry
  media.py        uploads, converts to WebP, SEO filenames, replacement, listing
  publish.py      pre-publish checks, git commit, git push
  web.py          the local web server, JSON API, and the single-page UI
See docs/ARCHITECTURE.md for the full picture.
"""
