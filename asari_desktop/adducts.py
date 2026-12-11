"""User-defined adduct table for khipu deconvolution and MS1 annotation.

asari reads its adduct lists from asari.default_parameters (adduct_search_patterns_pos,
adduct_search_patterns_neg, extended_adducts) and has no option to change them. The app
checks the user's table when a run is planned (`parse`), copies it into the job folder,
and the worker replaces those lists in place before asari starts (`apply`), so
deconvolute.py and annotate.py, which imported the same list objects, see the new ones.

Table: tab- or comma-separated, with a header row:

    mz_diff   name     type      mode
    21.98194  Na/H     primary   pos
    35.976678 M+Cl-    primary   neg
    18.033823 NH4      extended  both

- mz_diff: mass difference. For `primary`, relative to M+H+ (pos) or M-H- (neg); these
  start khipu's search and are the ions MS1 annotation matches. For `extended`, between
  any two ions of a compound (khipu's extended search, deconvolution only).
- type: primary (default) or extended.
- mode: pos, neg or both (default both).

Each list the table has rows for replaces asari's list; lists it has no rows for keep
asari's defaults.
"""

import csv
import io
import os

ENV = "ASARI_DESKTOP_ADDUCTS"
LISTS = {("primary", "pos"): "adduct_search_patterns_pos",
         ("primary", "neg"): "adduct_search_patterns_neg",
         ("extended", None): "extended_adducts"}
COLUMNS = ["mz_diff", "name", "type", "mode"]


class AdductTableError(ValueError):
    pass


def parse(path: str) -> dict:
    """{asari list name: [(mz_diff, name), ...]} for the lists the table defines."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise AdductTableError(f"Adduct table: cannot read {path}: {e}")
    first = text.splitlines()[0] if text.strip() else ""
    delim = "\t" if "\t" in first else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    header = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    rows = list(reader)
    if not {"mz_diff", "name"} <= set(header):
        raise AdductTableError("Adduct table needs a header row with at least the columns "
                               "mz_diff and name (optional: type, mode)")
    out = {}
    for n, raw in enumerate(rows, start=2):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(r.values()) or r.get("mz_diff", "").startswith("#"):
            continue
        try:
            mz = float(r["mz_diff"])
        except ValueError:
            raise AdductTableError(f"Adduct table line {n}: mz_diff {r['mz_diff']!r} is not a number")
        name = r["name"]
        if not name:
            raise AdductTableError(f"Adduct table line {n}: name is empty")
        kind = (r.get("type") or "primary").lower()
        mode = (r.get("mode") or "both").lower()
        if kind not in ("primary", "extended"):
            raise AdductTableError(f"Adduct table line {n}: type must be primary or extended")
        if mode not in ("pos", "neg", "both"):
            raise AdductTableError(f"Adduct table line {n}: mode must be pos, neg or both")
        if kind == "extended":
            keys = [LISTS[("extended", None)]]
        else:
            keys = [LISTS[("primary", m)] for m in (("pos", "neg") if mode == "both" else (mode,))]
        for k in keys:
            out.setdefault(k, []).append((mz, name))
    if not out:
        raise AdductTableError("Adduct table has no rows")
    return out


def write(table: dict, path) -> None:
    """Write a parsed table back as TSV (one row per list entry)."""
    lines = ["\t".join(COLUMNS)]
    for (kind, mode), key in LISTS.items():
        for mz, name in table.get(key, []):
            lines.append(f"{mz}\t{name}\t{kind}\t{mode or 'both'}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def default_table() -> dict:
    from asari import default_parameters as dp
    return {key: list(getattr(dp, key)) for key in LISTS.values()}


def default_tsv() -> str:
    buf = io.StringIO()
    buf.write("\t".join(COLUMNS) + "\n")
    for (kind, mode), key in LISTS.items():
        for mz, name in default_table()[key]:
            buf.write(f"{mz}\t{name}\t{kind}\t{mode or 'both'}\n")
    return buf.getvalue()


def apply(path: str) -> list[str]:
    """Replace asari's adduct lists with the table's (in place). Returns a summary."""
    from asari import default_parameters as dp
    table = parse(path)
    summary = []
    for key, entries in table.items():
        getattr(dp, key)[:] = entries
        summary.append(f"{key}: {len(entries)} ({', '.join(n for _, n in entries[:8])}"
                       f"{', …' if len(entries) > 8 else ''})")
    return summary


def apply_from_env() -> None:
    """In the worker, before asari runs: apply the job's table, if it has one."""
    path = os.environ.get(ENV)
    if path:
        print("Adduct table (Asari Desktop):\n  " + "\n  ".join(apply(path)) + "\n", flush=True)
