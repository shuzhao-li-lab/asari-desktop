"""Fix pymzml's ontology (OBO) loading in a frozen app.

pymzml picks an OBO version from its bundled files (run.py, using the package
folder; unbundled versions map to its default), but then loads the file
(obo.py) from next to sys.executable when frozen, where PyInstaller does not
put it. It then tries to download the file; that fails, and asari drops the
mzML file ("Failed to extract ...", one per CPU core), silently shrinking the
sample set.

This replaces OboTranslator.parseOBO to load from the package folder, the
same place run.py checked. Applied in the worker and in asari's
multiprocessing children (see __main__.py).
"""

import gzip
import os


def apply():
    import pymzml
    from pymzml import obo as obo_mod
    from pymzml.run import DEFAULT_OBO_VERSION

    obo_dir = os.path.join(os.path.dirname(pymzml.__file__), "obo")

    def parseOBO(self):
        self._OboTranslator__obo_parsed = True
        version = self.version or DEFAULT_OBO_VERSION
        path = os.path.join(obo_dir, f"psi-ms-{version}.obo")
        if not os.path.exists(path):
            path += ".gz"
        if not os.path.exists(path):
            path = os.path.join(obo_dir, f"psi-ms-{DEFAULT_OBO_VERSION}.obo.gz")
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as fh:
            collections, collect = {}, False
            for line in fh:
                if line.strip() in ("[Term]", ""):
                    collect = True
                    if collections:
                        self.add(collections)
                        collections = {}
                elif collect:
                    k = line.find(":")
                    collections[line[:k]] = line[k + 1:].strip()

    obo_mod.OboTranslator.parseOBO = parseOBO
