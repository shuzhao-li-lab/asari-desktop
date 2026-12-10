# Asari Desktop (test build)

A desktop version of [asari.app](https://asari.app): installed like a normal app, it runs a
local server and uses the web browser as its UI. Data are processed on the user's own computer
and read in place, with no upload.

```
Browser tab  ⇄  http://127.0.0.1:8765  ⇄  local server (FastAPI)  →  asari process (child process)
                                              │
                                              └ SQLite job list, logs, dashboard data
```

## Run from source

```bash
/usr/local/bin/python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m asari_desktop                 # menu-bar icon + opens the browser
.venv/bin/python -m asari_desktop --no-tray       # terminal only, Ctrl+C to quit
```

Options: `--port N` (default 8765, falls back to a free port), `--no-browser`, `--no-tray`.

## Build installers

| Platform | Command | Output |
|---|---|---|
| macOS (build on each arch) | `packaging/build_mac.sh` | `dist/Asari Desktop.app`, `dist/AsariDesktop-<v>-macos-<arch>.dmg` |
| Windows (build on Windows) | `packaging\build_windows.ps1` | `dist\AsariDesktop-<v>-windows-x64-setup.exe`, portable zip |

PyInstaller cannot cross-compile, so the Windows installer must be built on Windows: either on
a Windows PC (Python 3.13 + `winget install JRSoftware.InnoSetup`), or by GitHub Actions:
push this folder to a GitHub repository and `.github/workflows/build.yml` builds and tests
Windows x64, macOS Apple Silicon and macOS Intel, and attaches the installers to the run
(a `v*` tag also drafts a GitHub Release).

The Windows installer (Inno Setup, `packaging/installer.iss`) installs per user without an
admin prompt (`%LOCALAPPDATA%\Programs\Asari Desktop`), adds a Start-menu shortcut and an
uninstaller, upgrades in place, and keeps user data and results on uninstall.
Silent install: `setup.exe /VERYSILENT /CURRENTUSER`.

Test any build (isolated from a copy you are running; uses the public MT02 dataset or any
folder of mzML files):

```bash
.venv/bin/python packaging/smoke_test.py "dist/Asari Desktop.app/Contents/MacOS/AsariDesktop" <mzML folder> [--tray]
.venv\Scripts\python packaging\smoke_test.py dist\AsariDesktop\AsariDesktop.exe <mzML folder>
```

Measured on Apple Silicon (asari 2.1.18, Python 3.13): **app 148 MB, DMG 79 MB**.

For distribution beyond your own machines, macOS needs signing and notarization with an Apple
Developer ID (commands are printed by `build_mac.sh`). An unsigned Windows installer shows
"Windows protected your PC" (More info → Run anyway); signing options include Azure Trusted
Signing or an OV/EV code-signing certificate, applied to `AsariDesktop.exe` and the setup.exe.

## How it maps to the asari.app web stack

| asari.app (all-in-one-staging) | Asari Desktop |
|---|---|
| Angular UI (`/asari/`), Firebase login | `asari_desktop/ui/` (plain HTML/JS + Plotly, no build step); no login: a per-launch token |
| GAE nginx router → VM nginx → Flask | uvicorn + FastAPI on 127.0.0.1 (`server.py`) |
| `POST /req`, `/req/<token>/input_file` (upload), `/start` | `POST /api/jobs` with a local folder path; jobs start in turn |
| `GET /result/<token>` (polling) | `GET /api/jobs/{id}/events` (live log via server-sent events) |
| `/result/<token>/preview` (`preview_utils.py`) | `GET /api/jobs/{id}/preview` (`preview.py`, updated for asari 2.x output) |
| `/result/<token>/download` (tar.gz) | "Show results folder" opens Finder / Explorer |
| Celery + Redis + resource limiter | one runner thread; one job at a time; cancellable child process (`jobs.py`) |
| PostgreSQL `process_request` | SQLite in the user data folder |
| Notification email | none (the browser tab shows completion) |
| Same parameters: ion mode, ppm, Orbitrap/TOF (TOF thresholds as in `process_task.py`) | + CPU cores, + keep RT alignment data (`--diagnosis`) |

## Files

```
asari_desktop/
  __main__.py      entry; same executable runs the server or an asari job (--worker)
  launcher.py      single instance, port, browser, menu-bar icon
  server.py        API + static UI + local security checks
  jobs.py          SQLite job store, runner, cancel
  worker.py        runs `asari ...` in the child process
  preview.py       dashboard data from Feature_table.tsv and cmap.pickle
  pymzml_patch.py  fixes pymzml ontology loading in frozen apps (see below)
  tray.py          menu-bar / tray icon
  paths.py         per-user data and results folders
  ui/              index.html, app.js, style.css, vendor/plotly.min.js
packaging/         PyInstaller spec, build_mac.sh, build_windows.ps1, installer.iss (Inno Setup),
                   make_icons.py, smoke_test.py
.github/workflows/ build.yml: CI builds + tests on Windows and macOS
```

Per-user data (job list, logs, dashboard JSON, `app.log`):
macOS `~/Library/Application Support/AsariDesktop/`, Windows `%LOCALAPPDATA%\AsariDesktop\`.
Default results folder: `~/Documents/Asari Desktop results/`.

## Security model

Any web page the user visits can send requests to `127.0.0.1`, so the server:
- listens on 127.0.0.1 only;
- rejects requests whose `Host` is not `127.0.0.1`/`localhost` (DNS rebinding);
- requires a per-launch secret: the launch URL carries `?token=…`, exchanged once for an
  HttpOnly, `SameSite=Strict` cookie, which other sites' requests do not carry;
- rejects state-changing requests from foreign `Origin`s; no CORS.

## Notes from testing

- `pymzml` loads its ontology (OBO) files from next to `sys.executable` in a frozen app, not
  where PyInstaller puts them. It then tries to download them, fails, and asari **drops the
  file** ("Failed to extract …", one file per CPU core). In the first build, 12 of 46 samples
  went missing without any error status. `pymzml_patch.py` fixes this. With the fix, the
  packaged app's `Feature_table.tsv` is byte-identical to a source run on the same data.
  Worth reporting upstream to pymzml.
- asari's `--ppm` is an integer argument. The web task passes `str(analysis_input['ppm'])`,
  which would fail if the UI ever sends a float such as `5.0`. The desktop app rounds to an
  integer.
- `asari viz` (panel/holoviews) is not bundled, to keep the size down; the dashboard in the
  browser replaces it.
