"""Entry point.

The same executable plays two roles, so a frozen (PyInstaller) build needs no
separate `asari` binary:

    asari-desktop                 launch server, tray icon and browser
    asari-desktop --worker ...    run `asari ...` (used for each job)
"""

import multiprocessing
import os
import sys

# Runs at import, so it also applies in asari's multiprocessing children, which
# re-import this module (dev) or the frozen entry script; they inherit the env vars.
if os.environ.get("ASARI_DESKTOP_WORKER"):
    # A windowed Windows .exe has no stdout/stderr (None): asari's print() output
    # would be lost and tqdm would crash. Append to the job log instead.
    if (sys.stdout is None or sys.stderr is None) and os.environ.get("ASARI_DESKTOP_LOG"):
        _log = open(os.environ["ASARI_DESKTOP_LOG"], "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    try:
        from asari_desktop.pymzml_patch import apply as _patch_pymzml
        _patch_pymzml()
    except Exception as _e:  # never block processing
        print(f"pymzml patch not applied: {_e}", file=sys.stderr)


def main():
    # Must run first: asari uses multiprocessing, and in a frozen app the
    # child processes re-launch this executable.
    multiprocessing.freeze_support()

    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        from asari_desktop.worker import run
        sys.exit(run(sys.argv[2:]))

    from asari_desktop.launcher import launch
    launch(sys.argv[1:])


if __name__ == "__main__":
    main()
