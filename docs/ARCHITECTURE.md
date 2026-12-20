# Deandos Manager — architecture guide

A local app for editing and publishing the Deandos website. Runs on
`127.0.0.1:8798` and drives the website repository (`~/deandos-openpeeps` for
the redesign, or whichever `site_path` names). Read this, then the site's
`docs/ARCHITECTURE.md`.

## 1. Layout

```
manager.py                 command line: serve | open | status
manager.config.json        your local settings (git-ignored; copy from the example)
manager.config.example.json
deandos_manager/
  __init__.py              module map
  config.py                paths, SECTIONS (content folders), labels, config loading
  content.py               read entries (frontmatter + body), flags problems
  services.py              start/stop the Decap proxy (8081) and preview server (8083)
  docx_import.py           Google Doc (.docx) -> draft entry + WebP images
  media.py                 image library: upload, SEO names, replace, reference rewriting
  publish.py               pre-publish checks, commit, push (only source folders)
  web.py                   HTTP server, JSON API, Host-header protection
  ui.html                  the single-page UI (Dashboard, Editor, Media, Import, Publish)
test_manager.py            unit tests (python3 -m unittest test_manager)
scripts/push_to_github.sh  pushes both repositories over SSH (run in your Konsole)
docs/ARCHITECTURE.md       this file
```

## 2. How a request flows

| Action | UI | API | Module(s) | Writes |
|---|---|---|---|---|
| See status | Dashboard | `GET /api/status` | content, services | nothing |
| Start/stop editor | Dashboard | `POST /api/service` `{name, action}` | services | state file |
| Edit content | Editor tab | (Decap talks to the proxy directly) | Decap | site `src/` |
| Upload image | Media | `POST /api/media/upload?kind=content&section&slug&role&alt` (raw body) | media | `src/img/<section>/` |
| Upload art | Media | `POST /api/media/upload?kind=ui&name` | media | `src/img/ui/` |
| Replace image | Media | `POST /api/media/replace?old&mode&new_name&alt` (raw body) | media | image file (+ references if rename) |
| Import Google Doc | Import | `POST /api/import?section&filename` (raw .docx body) | docx_import | `src/content/<section>/`, `src/img/<section>/` |
| Check | Publish | `POST /api/checks` | publish | nothing (build output goes to `public/`) |
| Publish | Publish | `POST /api/publish` `{message}` | publish | git commit + push |
| Changed files | Publish | `GET /api/git` | publish | nothing |
| Media list | Media | `GET /api/media` | media | nothing |

Errors come back as `{"ok": false, "message": "..."}` with HTTP 400 and a
sentence a person can act on.

## 3. Key rules

- **Local only**: the server binds to 127.0.0.1 and rejects any Host header that is not localhost.
- **Drafts**: imports are always `draft: true`. Publishing excludes drafts via the site build.
- **Alt text**: entry images require alt text (upload refuses without it).
- **Staging**: publishing only stages `src/`, `templates/`, build config, and `docs/`. Build output and local settings are never staged.
- **Replacement**: `in-place` keeps the filename (drop-in art). `rename` writes a new SEO name, rewrites every reference in content/data/template files, and removes the old file.

## 4. Adding a section

1. Add the folder to `SECTIONS` and the label to `SECTION_LABELS` in `config.py`.
2. Add a Decap collection to the site's `src/admin/config.yml` with the same fields.
3. Add the matching page templates in the site (see the site's architecture guide, section 4).
4. Run `python3 -m unittest test_manager`.

## 5. Tests

`python3 -m unittest test_manager` covers: .docx parsing (title, metadata, bold, lists, images, the END marker, block spacing, no overwrite), entry scanning (alt-text flag), and media (alt required, SEO names, no overwrite, rename rewrites references and alt, in-place keeps the name, reference counts).

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Editor is blank or says "Network error" | Proxy not running | Dashboard → Start editor proxy |
| Editor shows the site but nothing saves | Preview not running, or proxy on another port | Start both; check `proxy_port` in the config |
| Publish says "Production build" failed | A template or content error | Read the message; run `npm run build` in the site folder |
| Publish says "Push failed" | SSH key locked, or no remote | Push from your Konsole with `scripts/push_to_github.sh` |
| An image is missing on the live site | Reference points at a renamed file | Media → check "Used by"; re-run Replace in rename mode |
| `npx` not found | Node path | Set `node_bin_dir` in `manager.config.json` |

Logs: `~/.local/state/deandos-manager/` (`proxy.log`, `preview.log`, `manager.log`).

## 7. Known gaps

- No deployment to cPanel yet (Phase 9f).
- Project status values are fixed in the editor config, not editable in settings.
- SVG placeholders cannot be replaced in place (upload WebP/PNG/JPEG art; rename mode updates references).

## Step 2 additions (2026-12-20)

### Timestamps (`timestamps.py`)
- `date` = published moment, `updated` = last material change. Both are stored in UTC with a `Z` suffix.
- Decap writes local clock times with no zone. `normalize_site()` converts them using the entry timezone
  (`entry_timezone` in `manager.config.json`; default: this machine's zone). It runs before every publish,
  and the preview runs it within about 2 seconds of a save. It is idempotent.
- `stamp_staged()` runs from the git pre-commit hook (`python3 manager.py install-hook` installs it into the
  site repo's `.git/hooks/`, which is never committed). It sets `updated` when a staged content file changed
  in a way that is more than: a date change, or an internal-link insertion. New files get no `updated` line
  until their first change after publishing.
- Templates render times in UTC and label them "UTC". JSON-LD `dateModified` and sitemap `lastmod` use `updated`.

### Uploads (`ingest_uploads()`)
- Decap uploads land in `src/img/uploads/`. On publish, any upload an entry references is converted to WebP,
  named `<section>-<slug>-hero.webp`, moved to the section folder, and the reference is rewritten. Unused uploads
  are listed by the "Upload folder" check.

### Links hub (`links.py`)
- `src/_data/links.json`: groups of items with label, url (http or https only), note, and rel (`""`,
  `nofollow`, `sponsored nofollow`). Each address may appear once across the hub.
- Health checks run `curl` against each address (HEAD first, then a small GET when HEAD errors).
  Results go to the manager state folder, not the repo, so checks never create commits.

### Interlinks (`interlinks.py`)
- Suggestions: TF-IDF cosine over title (3x), tags and excerpt (2x), and body (1x), for published pages in the
  blog, recipes, photos, and projects sections (the sections that have public entry pages).
- `insert_link()` changes one phrase in one file, only on request, and refuses a second link to the same target.
- Health: orphans, thin pages (one inbound link), broken internal links, generic anchor text.

### Known limits
- Reading and Music have no public entry pages, so they cannot be link targets or sources yet.
- Interlinks uses the target's title as the anchor. Other phrasings are typed in by hand.
