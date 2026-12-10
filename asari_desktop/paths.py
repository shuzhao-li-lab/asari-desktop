"""Per-user locations for app data and default results."""

import os
import subprocess
import sys
from pathlib import Path

from platformdirs import user_data_dir, user_documents_dir

from asari_desktop import APP_NAME


def data_dir() -> Path:
    """Database, logs, previews, instance lock. ASARI_DESKTOP_DATA_DIR overrides (tests)."""
    p = Path(os.environ.get("ASARI_DESKTOP_DATA_DIR") or user_data_dir(APP_NAME, appauthor=False))
    for sub in ("", "logs", "previews"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def default_results_dir() -> Path:
    return Path(user_documents_dir()) / "Asari Desktop results"


def ui_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent))
    return base / "asari_desktop" / "ui"


def reveal(path: str):
    """Open a folder in Finder / Explorer / the file manager."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
    elif sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", path])
