# Asari Desktop (test build)

A desktop version of [asari.app](https://asari.app): installed like a normal app, it runs a
local server and uses the web browser as its UI. Data are processed on the user's own computer
and read in place, with no upload.

```
Browser tab  ⇄  http://127.0.0.1:8765  ⇄  local server (FastAPI)  →  asari <subcommand> (child process)
                                              │
                                              └ SQLite job list, logs, dashboard data
```

## What it does

All of asari 2.1.19's processing subcommands and workflows, with their parameters. The
subcommands are modular: each runs on its own inputs, in any order, and Peek is standalone.

| Subcommand | Workflows | Input |
|---|---|---|
| Process | LC-MS, GC-MS, LC-MS/MS (DDA), MS/MS only, direct infusion | folder of mzML files (optionally a subset) |
| Deconvolute | LC-MS, LC-MS/MS, GC-MS | a feature table (file or folder) |
| Annotate | LC-MS (m/z or m/z + RT, optional pre-annotation), LC-MS/MS, MS/MS, GC-MS | a feature table, MS/MS spectra or GC pseudospectra |
| Join | LC-MS, GC-MS, LC-MS/MS | two or more results (feature tables, or annotations to combine) |
| Peek | – | one mzML file |

The form is generated from `/api/schema`, which `schema.py` builds from the installed asari
(its `PARAMETERS` defaults and argparse help) plus a curated catalog of about 65 parameters:
which subcommand/workflow each applies to, its group, type, choices and conditions (for
example the RT tolerance shows only for the `rtmz` search). Parameters asari has but the
catalog does not list are still shown, under "Other parameters". Each run shows the exact
`asari` command and parameter file, so a run can be repeated on the command line.

Inputs can be chosen as files or folders, or picked from earlier runs whose results fit.
A finished run shows result files with a table/text viewer, the README asari writes, and for
feature tables (Process and Join) the dashboard.

Adduct table: for khipu deconvolution and MS1 annotation (LC-MS, LC-MS/MS) users can give
their own adducts as a TSV/CSV (`mz_diff`, `name`, `type` primary/extended, `mode`
pos/neg/both); the form links asari's own table as a starting point. asari has no option
for this, so the app copies the table into the job folder and the worker replaces asari's
adduct lists before asari runs (`adducts.py`); the run log lists what was applied.

How parameters are passed (`command.py`): CPU cores go to `-c`; mass tolerance to `--ppm`
and `max_retention_shift` to `--max_retention_shift`; `min_prominence_threshold` and
`cal_min_peak_height` are CLI flags too, because asari recomputes them from `min_peak_height`
unless they are given on the command line. Everything else set in the form goes into a
`parameters.yaml` given with `-p`, which asari merges into its defaults. The form sends only the
values that differ from the defaults (plus `--diagnosis`, on by default in the app for the RT
alignment plot), so the command stays short. `--ppm` and `--max_retention_shift` work from
asari 2.1.19; with an older asari the app puts those two in the YAML file instead.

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

## Compared with asari.app

asari.app runs `asari process` on a server for uploaded files. Asari Desktop runs every asari
subcommand on the user's own computer, reading data in place (no upload), with no login, one
run at a time, and the same results dashboard. The TOF thresholds used by asari.app are
available as a preset.

## Files

```
asari_desktop/
  __main__.py      entry; same executable runs the server or an asari job (--worker)
  launcher.py      single instance, port, browser, menu-bar icon
  server.py        API + static UI + local security checks
  schema.py        subcommands, workflows and parameter catalog for the form (/api/schema)
  command.py       validates a request and builds the asari arguments + parameters.yaml
  jobs.py          SQLite job store, runner, cancel, result detection
  worker.py        runs `asari ...` in the child process
  preview.py       dashboard data from a feature table and cmap.pickle
  pymzml_patch.py  fixes pymzml ontology loading in frozen apps (see below)
  tray.py          menu-bar / tray icon
  paths.py         per-user data and results folders
  ui/              index.html, app.js, style.css, vendor/plotly.min.js
packaging/         PyInstaller spec, build_mac.sh, build_windows.ps1, installer.iss (Inno Setup),
                   make_icons.py, smoke_test.py, third_party_licenses.py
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
- Two asari CLI bugs found while testing were fixed in asari 2.1.19: `--ppm` was ignored
  (stored as an unused `ppm`), and `--max_retention_shift` stopped with a `TypeError`. Checked
  with 2.1.19 on MT02: `--ppm 3` gives 8,328 features, `--ppm 2.5` 8,340.
- asari bundles no MS/MS library. `annotate --workflow LCMSMS/MSMS` without `--db` prints a
  note and exits 0 with no results, so the app requires a library file for it, and flags any
  run that finishes without result files.
- `asari viz` (panel/holoviews) and matplotlib are not bundled, to keep the size down; the
  dashboard in the browser replaces `viz`. Options that need matplotlib (GC mirror plots,
  scan plots in `peek`) are skipped by asari with a note.

## License

BSD 3-Clause (see `LICENSE`), as asari. Each build includes `LICENSE` and
`THIRD_PARTY_LICENSES.txt`, the licenses of all bundled software, generated by
`packaging/third_party_licenses.py` from what PyInstaller collected (macOS:
`Asari Desktop.app/Contents/Resources/`; Windows: next to `AsariDesktop.exe`).
