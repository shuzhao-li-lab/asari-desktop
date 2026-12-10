"""Write THIRD_PARTY_LICENSES.txt for a build: the licenses of everything bundled.

Called from asari_desktop.spec with the top-level module names PyInstaller collected,
so the list matches what is in the app on that platform (e.g. pyobjc on macOS only).
Each distribution's own license files are included in full; for wheels that bundle
shared libraries (numpy, scipy, pillow), those files also cover the libraries.
"""

import importlib.metadata as md
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Build tools in the same environment that do not end up in the app.
BUILD_ONLY = {"pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "macholib", "pefile",
              "pip", "setuptools", "wheel"}
LICENSE_WORDS = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")

HEADER = """Asari Desktop: third-party software
====================================

Asari Desktop is distributed under the BSD 3-Clause License (see LICENSE).
It bundles the software listed below, each under its own license, reproduced in full.

pystray is licensed under the GNU LGPL v3. In this app it is a separate Python package
inside the application folder; you may replace it with a modified version. Its source
is available at https://github.com/moses-palmer/pystray .

"""


def _license_name(dist) -> str:
    m = dist.metadata
    name = m.get("License-Expression") or ""
    if not name:
        lic = (m.get("License") or "").strip()
        name = lic.splitlines()[0][:80] if lic and len(lic) < 200 else ""
    if not name:
        cls = [c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
        name = ", ".join(cls)
    return name or "see license text"


def _license_texts(dist) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        if any(w in Path(str(f)).name.upper() for w in LICENSE_WORDS):
            try:
                out.append((str(f), Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
    return out


def distributions_for(modules) -> list:
    by_module = md.packages_distributions()
    names = set()
    for mod in modules:
        names.update(by_module.get(mod, []))
    dists = {}
    for n in names:
        try:
            d = md.distribution(n)
        except md.PackageNotFoundError:
            continue
        key = d.metadata["Name"].lower()
        if key not in BUILD_ONLY:
            dists[key] = d
    return [dists[k] for k in sorted(dists)]


def _python_license() -> str:
    for p in (Path(sys.base_prefix) / "LICENSE.txt",
              Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt"):
        if p.exists():
            return p.read_text(encoding="utf-8", errors="replace")
    return "Python Software Foundation License Version 2: https://docs.python.org/3/license.html\n"


def write(out_path, modules) -> Path:
    dists = distributions_for(modules)
    rule = "\n" + "=" * 78 + "\n"
    parts = [HEADER, "Contents\n--------\n"]
    parts += [f"  {d.metadata['Name']} {d.version}: {_license_name(d)}\n" for d in dists]
    parts += ["  plotly.js 2.35.2: MIT\n",
              f"  Python {sys.version.split()[0]}: PSF-2.0\n",
              "  PyInstaller bootloader: GPL-2.0-or-later with the PyInstaller bootloader exception\n"]

    for d in dists:
        parts.append(f"{rule}{d.metadata['Name']} {d.version}  ({_license_name(d)})\n"
                     f"{d.metadata.get('Home-page') or ''}{rule}")
        texts = _license_texts(d)
        if not texts:
            parts.append("No license file in the distribution; license: " + _license_name(d) + "\n")
        for fname, text in texts:
            parts.append(f"--- {fname} ---\n{text.rstrip()}\n\n")

    plotly = ROOT / "asari_desktop" / "ui" / "vendor" / "plotly.min.js"
    head = plotly.read_text(encoding="utf-8", errors="replace")[:400].split("*/")[0] + "*/"
    parts.append(f"{rule}plotly.js 2.35.2  (MIT){rule}{head}\n"
                 "Full license: https://github.com/plotly/plotly.js/blob/master/LICENSE\n")
    parts.append(f"{rule}Python {sys.version.split()[0]}  (PSF-2.0){rule}{_python_license()}")
    parts.append(f"{rule}PyInstaller bootloader{rule}"
                 "The executable that starts the app is the PyInstaller bootloader, licensed under\n"
                 "the GNU GPL v2 or later with an exception that allows its use in programs under\n"
                 "any license: https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt\n")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(parts), encoding="utf-8")
    return out


if __name__ == "__main__":
    # Rough preview without a build: everything installed except build tools.
    mods = set(md.packages_distributions())
    p = write(ROOT / "build" / "THIRD_PARTY_LICENSES.txt", mods)
    print(p, p.stat().st_size)
