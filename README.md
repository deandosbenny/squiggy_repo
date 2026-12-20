# Deandos Manager

A local editor and publisher for the Deandos website (Eleventy). Private.

## What it does
- **Dashboard:** entry counts, drafts, items that need attention, and start/stop for the editor proxy and preview server.
- **Editor:** the open-source Decap CMS, served through the site's preview server. Edits write straight to the site's files.
- **Import .docx:** download a Google Doc as Word (.docx) and import it as a draft. Headings, bold text, lists, images, and metadata lines (Category, Tags, Excerpt, Image alt, …) are converted automatically.
- **Publish:** runs pre-publish checks (alt text, production build, draft handling), then commits and pushes the site repository and reports the result.
- **Lenny Hub:** launch and open from the Hub card (port 8798), or run `deandos-manager open`.

## Requirements
- Python 3.10+ with `pyyaml` and `pillow` (`pip install pyyaml pillow`)
- Node.js 20+ (the site's Node install; set `node_bin_dir` in the config)
- The site repository cloned locally (see `manager.config.json`)

## Set up on a new device
1. Clone this repository (private): `git clone git@github.com:<you>/deandos-manager.git ~/deandos-manager`
2. Install Python packages: `pip install pyyaml pillow`
3. Clone the site repository, then copy `manager.config.example.json` to `manager.config.json` and set `site_path`.
4. Install the site's packages in the site folder: `npm install`
5. Run `python3 manager.py open` (or open it from Lenny Hub).

## Configuration (`manager.config.json`, not committed)
| key | meaning |
|---|---|
| `site_path` | the site repository folder |
| `node_bin_dir` | folder containing `node` and `npx` |
| `manager_port` | this app (8798) |
| `preview_port` | the site preview server (8083) |
| `proxy_port` | the Decap editor proxy (8081) |

## Safety
- Binds to 127.0.0.1 only, and rejects requests whose Host is not localhost.
- The Decap proxy has no login; keep it on localhost (its default).
- Drafts never publish: production builds skip `draft: true` entries.
- Publishing only stages `src/`, `templates/`, and build configuration, never secrets or `public/`.

## Tests
`python3 -m unittest test_manager`

## Open items
- Media library with automatic SEO filenames (planned: 9c)
- Edit the About page, navigation, and settings from the manager (Decap settings collections are available now)
- Deployment: GitHub Actions FTP to cPanel (9f). Until then, "Publish" pushes the repository.
