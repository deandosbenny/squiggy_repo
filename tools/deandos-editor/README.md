# Deandos Editor (combined GUI editor + shared view)

One local app for changing Deandos.com by talking to the local LLM. Port 8802,
Desktop + Applications shortcut "Deandos Editor" (`launch.sh`).

## Panels
- **Live preview** — the built site (`<site>/public`) served same-origin under
  `/preview/`. Turn **🎯 Select element** on, then click anything. The editor
  reports the element (page, tag, text, alt, image, CSS path) and maps it to
  likely source files under `src/` (entry page by slug, image filename, alt,
  visible text, CSS rules). The top file opens in the editor.
- **Chat** — talk to the local model (Lenny Local LLM on 8794, CUDA, no credits). The
  selected element and its candidate files are attached automatically. Edits are
  proposed as exact find/replace pairs, shown as a diff, and applied only after
  you approve (backup first, then rebuild with the build log). Image/background
  replacement requests (naming an image file on disk) are handled deterministically:
  the app proposes copying/converting the image into `src/img/...` and updating the
  matching CSS background, as one approval step.
- **Editor** — manual view/save (backed up). Restore last backup in the header.

## Site and config
- Site: `~/.config/deandos-editor.json` → `site_path` (`~/deandos-openpeeps`, the live
  redesign on 8083) and `llm_url` (`http://127.0.0.1:8794/v1`).
- Manager (port 8798) stays the publish/Decap side; linked from the header.

## Safety
- Bound to 127.0.0.1; Host header checked; writes need the per-session token.
- Preview serves only files under `public/` (traversal tested).
- LLM never writes files; every edit is validated (unique exact match, `src/` only).

## Tests
`python3 test_deandos_editor.py` (10 tests: parsing, apply/restore, path escape,
preview injection, traversal, element locating).

## Known limits
- Interactive select can't be driven headlessly here; the script and message
  contract are verified statically and via the locate API. Real-click check is
  the owner's first use.
- Site JS that fetches absolute JSON (search/filter) may not work inside the
  preview; the static pages do.
- Text matching is against markdown source, so curly quotes or markdown
  emphasis can prevent a text match; the image/slug/alt signals still catch it.
