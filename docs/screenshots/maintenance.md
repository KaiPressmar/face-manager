# Capture and verify README screenshots

Refresh the pictures when a pull request changes a view or workflow shown in
the README. During release preparation, check the whole tour against the release
candidate and refresh any affected pictures that were missed.

1. Find the README image and its caption for each changed view. Check linked
   in-app help and tour instructions so they use the labels in the app.
2. Run the frontend and backend from the branch being documented. Point
   `FACE_MANAGER_DATA_DIR` at a temporary directory and use real,
   redistributable photographs in the example library. Build representative
   groups, suggestions, and archive entries with example assignments. The
   README links to the public portrait sources and
   [photo-credits.md](photo-credits.md) lists the public landscape photos.
   Credit any new photos with their source and license.
3. Capture the actual UI after the relevant controls and images have rendered.
   Use the tour's dark theme for consistency. Capture the desktop view and, when
   the workflow adapts to viewport size, a representative compact view. The
   optional `UI_SMOKE_SCREENSHOT_DIR` output of `scripts/check-ui.sh` can help
   inspect UI states. Use the applicable demo library or a scenario-specific
   capture for images that are not produced by that smoke suite.
4. Open and inspect the capture at its displayed size. Check that the expected
   labels, example photos, and workflow state are visible. Save the image as
   WebP in `docs/screenshots/`. Reuse existing filenames when they still
   describe the same view, and update the corresponding README links and alt
   text when adding or replacing a scene.
5. Run the link check below from the repository root. Record captured views and
   the compact viewport, if applicable, in the pull request.

## Scripted capture

`scripts/readme-screenshots.sh` re-creates most people, photo, map, help,
settings, and activity pictures in one run. It builds a temporary library with
`scripts/readme-screenshot-fixture.py`, starts the backend and a production
frontend build (`vite build` plus `vite preview`), captures each scene with
Playwright (`scripts/readme-screenshots.cjs`), and writes WebP files to
`docs/screenshots/`. It downloads the public portraits and the Vistarium copies
of the NPS photos listed in [photo-credits.md](photo-credits.md) into a cache;
it never writes originals into the repository.

```sh
./scripts/readme-screenshots.sh
README_SCREENSHOTS_ONLY=people-review,photo-map ./scripts/readme-screenshots.sh
```

| Variable                                                    | Default                  | Purpose                                                                                                                                                          |
| ----------------------------------------------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `README_SCREENSHOT_API_PORT` / `README_SCREENSHOT_WEB_PORT` | `8197` / `5197`          | Backend and preview ports.                                                                                                                                       |
| `README_SCREENSHOT_OUT`                                     | `docs/screenshots`       | Output folder for the WebP files.                                                                                                                                |
| `README_SCREENSHOT_SOURCES`                                 | inside the work folder   | Reusable download cache for source photos.                                                                                                                       |
| `README_SCREENSHOT_MODELS`                                  | `SOURCES/models`         | Reusable cache for the two search models (about 375 MB), which the `search` and `indexing` phases download from the app's own sources. They are never committed. |
| `README_SCREENSHOTS_ONLY`                                   | all scenes               | Comma-separated scene names.                                                                                                                                     |
| `README_SCREENSHOT_DEBUG_DIR`                               | unset                    | Folder for a screenshot of a failed scene.                                                                                                                       |
| `README_SCREENSHOT_WORK`                                    | `/tmp/face-manager-demo` | Work folder; it must not exist yet. Photo paths in some pictures show it.                                                                                        |
| `README_SCREENSHOT_KEEP`                                    | unset                    | Set to `1` to keep the work folder.                                                                                                                              |

The fixture stores synthetic face embeddings, so the app computes suggestions,
Pro Person batches, outliers, and assignment review itself at startup. The
September 2025 trip in the example photos starts and ends near places in the
map's place index, so the trip suggestion is named „Grand Canyon Village –
Moab“. Scenes that assign faces (`people-unnamed`, `people-history`) run last.
Later phases restart the backend on fresh copies of the library, prepared with
`readme-screenshot-fixture.py --variant <phase>`:

| Phase            | Library state                                                                                                                                     | Scenes                                                                                                           |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `import-review`  | A finished import with two new faces and a skipped DNG file                                                                                       | `people-import-review`, `activities`                                                                             |
| `source-offline` | A managed folder that is missing, with an import waiting for it                                                                                   | `photo-source-unavailable`                                                                                       |
| `shared-library` | An empty sync folder; the backend runs with `FACE_MANAGER_SHARED_LIBRARY_PREVIEW=1` and `FACE_MANAGER_SHARED_LIBRARY_WRITE_TEST=1`                | `shared-library`                                                                                                 |
| `recovery`       | An interrupted restore that asks for an external backup                                                                                           | `settings-recovery`                                                                                              |
| `search`         | Both search models installed; the scenes switch the indexes on and wait until all 155 photos are prepared                                         | `semantic-photo-search`, `visual-photo-search` (real queries and results)                                        |
| `indexing`       | Both models installed, indexes off; the scene switches them on and captures the activity popover while the content index is between 35 % and 65 % | `photo-index-activities` (real, not mocked; no „Wartezeit“ is shown because nothing waits on a healthy computer) |
| `wlan`           | The API is served by `scripts/lan-ui-fixture.py` together with the phone page (a build of `frontend/lan`)                                         | `wlan-access` (also writes `wlan-mobile` and `wlan-access-compact`)                                              |

The `wlan` scenes run the real pairing flow: a desktop window with the app's `window.pywebview.api.lan_access` bridge
(backed by the fixture's control routes), a phone-sized browser that opens the invitation, „Zulassen“ in the dialog, and
a second device that is then closed. Only the invitation host is rewritten to the published start page. They need a
private IPv4 interface (set `FACE_MANAGER_LAN_BIND` if there are several); without one the script skips the phase.
Chromium is started with `--no-proxy-server` for it. Headless Chromium sends no recognisable browser name, so the
devices are renamed to „Safari auf iPhone“ and „Safari auf iPad“ through the dialog's „Umbenennen“.

`people-shared-review` is the only picture that uses mocked responses: it needs a second computer that wrote a different
decision into the sync folder, so the scene answers `GET /api/shared-library` and the evidence request of one case with
server-shaped data (a conflict between „Eileen Collins“ and an unknown person; face crops from the example library).

The `updates` scene answers the release check in the browser with a fixed next
version, so it never contacts GitHub. The script captures a production build,
as users see the app. Open each result and check it before committing.

Set `README_SCREENSHOT_LIGHT_OUT` to an absolute directory to check the same scenes as PNGs with a light system theme. For example, use it with the map and photo book scenes. The demo library keeps online map details off for reproducible captures.

The photo book pictures (`photobook*`) open the dialog for the example trip. The pictures `photobook-layout-comparison`,
`photobook-basemap-comparison` and `photobook-format-comparison` are composite sheets without any app interface and are
not produced by this script.

## Link check

```sh
python3 - <<'PY'
from pathlib import Path
import re

readme = Path("README.md").read_text(encoding="utf-8")
paths = re.findall(r"!\[[^\]]*\]\((docs/screenshots/[^)]+)\)", readme)
assert paths, "No README screenshot links found"
for name in paths:
    path = Path(name)
    assert path.is_file() and path.stat().st_size, f"Missing or empty: {path}"
print(f"Checked {len(paths)} README screenshot links.")
PY
```
