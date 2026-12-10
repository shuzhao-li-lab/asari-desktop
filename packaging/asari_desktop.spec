# PyInstaller spec for Asari Desktop (macOS .app and Windows folder build).
# Build with packaging/build_mac.sh or packaging/build_windows.ps1.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from asari_desktop import __version__  # noqa: E402

datas = [(str(ROOT / "asari_desktop" / "ui"), "asari_desktop/ui")]
for pkg in ("asari", "pymzml", "mass2chem", "khipu"):
    datas += collect_data_files(pkg)

hiddenimports = (
    # asari.dashboard (`asari viz`) needs panel/holoviews, which are not bundled.
    collect_submodules("asari", filter=lambda m: m != "asari.dashboard")
    + collect_submodules("uvicorn")
    + collect_submodules("asari_desktop")
)

# Large packages asari does not need at runtime.
excludes = ["tkinter", "IPython", "jupyter", "notebook", "pytest", "PyQt5", "PySide6", "panel",
            "bokeh", "holoviews"]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

ICONS = ROOT / "build" / "icons"        # from packaging/make_icons.py
icon = ICONS / ("icon.ico" if sys.platform == "win32" else "icon.icns")

exe = EXE(
    pyz, a.scripts, [],
    icon=str(icon) if icon.exists() else None,
    exclude_binaries=True,           # one-folder build: fast start, works with multiprocessing
    name="AsariDesktop",
    console=False,                   # no terminal window; logs go to the app data folder
    target_arch=None,                # native arch of the build machine (build arm64 and x86_64 separately)
)

coll = COLLECT(exe, a.binaries, a.datas, name="AsariDesktop")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Asari Desktop.app",
        bundle_identifier="org.metabolomics.asari-desktop",
        icon=str(ICONS / "icon.icns") if (ICONS / "icon.icns").exists() else None,
        version=__version__,
        info_plist={
            "LSUIElement": True,     # menu-bar app: no Dock icon, quit from the menu-bar icon
            "NSHighResolutionCapable": True,
            "CFBundleShortVersionString": __version__,
        },
    )
