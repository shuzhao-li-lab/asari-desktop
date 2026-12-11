"""Runs asari in a child process, equivalent to the `asari` console script."""

import sys


def run(args):
    # Line-buffer output so the UI can stream the log as it is written.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(line_buffering=True)

    from asari.main import main as asari_main
    from asari_desktop.adducts import apply_from_env

    apply_from_env()          # the job's adduct table, if any (see adducts.py)

    sys.argv = ["asari", *args]
    try:
        asari_main()
    except SystemExit as e:
        return e.code or 0
    return 0
