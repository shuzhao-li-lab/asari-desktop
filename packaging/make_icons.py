"""Render the app icon to build/icon.ico (Windows) and build/icon.icns (macOS)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from asari_desktop.tray import make_icon  # noqa: E402

out = ROOT / "build" / "icons"
out.mkdir(parents=True, exist_ok=True)
img = make_icon(1024)
img.save(out / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
img.save(out / "icon.icns")
img.resize((256, 256)).save(out / "icon.png")
print("icons written to", out)
