"""Turn a run request from the UI into an asari command and parameter file.

A user adduct table (adduct_table) is not an asari option: it is checked here, copied
into the job folder as adducts.tsv and applied by the worker (see adducts.py).

Values the user changed go into a YAML parameter file (`asari -p`), not CLI
flags, because in asari 2.1.18:
- `--ppm` is recorded but not applied (mz_tolerance_ppm stays 5);
- `--max_retention_shift` crashes (string compared with int);
- many parameters (e.g. mass_range, signal_noise_ratio) have no CLI flag.
Exception: min_prominence_threshold and cal_min_peak_height are recomputed by
asari from min_peak_height unless given on the command line, so they go there.
"""

import glob
import os
import shlex
from pathlib import Path

import yaml

from asari_desktop import adducts
from asari_desktop.jobs import list_mzml
from asari_desktop.schema import SUBCOMMANDS, applies, param_index

# Passed as CLI flags. The first two must be: asari recomputes them from min_peak_height
# unless they come from the command line. --ppm and --max_retention_shift work from
# asari 2.1.19 (before, --ppm was ignored and --max_retention_shift crashed), so with an
# older asari those two go into the parameter file instead.
CLI_FLAGS = {"min_prominence_threshold": "--min_prominence_threshold",
             "cal_min_peak_height": "--cal_min_peak_height",
             "mz_tolerance_ppm": "--ppm",
             "max_retention_shift": "--max_retention_shift"}
CLI_FIXED_IN = {"mz_tolerance_ppm": (2, 1, 19), "max_retention_shift": (2, 1, 19)}


def _asari_version() -> tuple:
    import asari
    try:
        return tuple(int(x) for x in asari.__version__.split(".")[:3])
    except ValueError:
        return (0,)


def _num(v) -> str:
    """5.0 -> '5', 2.5 -> '2.5'"""
    return str(int(v)) if float(v).is_integer() else repr(float(v))


class RequestError(ValueError):
    pass


def _choices(p, workflow):
    return (p.get("choices_by_workflow") or {}).get(workflow) or p.get("choices") or []


def _visible(p, values, subcommand):
    """Evaluate show_if against the submitted values (or defaults)."""
    cond = (p.get("show_if_sub") or {}).get(subcommand, p.get("show_if")) or {}
    idx = param_index()
    for key, want in cond.items():
        have = values.get(key, (idx.get(key) or {}).get("app_default", (idx.get(key) or {}).get("default")))
        if key == "search_algorithm" and key not in values:
            continue          # default depends on workflow; let the value through
        wants = want if isinstance(want, list) else [want]
        if have not in wants:
            return False
    return True


def clean_values(subcommand: str, workflow: str | None, values: dict) -> dict:
    """Validate and coerce values; drop ones that do not apply or are left empty."""
    idx = param_index()
    out = {}
    for key, v in (values or {}).items():
        p = idx.get(key)
        if p is None:
            raise RequestError(f"Unknown parameter: {key}")
        if not applies(p, subcommand, workflow) or v is None or v == "":
            continue
        t, label = p["type"], p["label"]
        try:
            if t == "int":
                if isinstance(v, float) and not v.is_integer():
                    raise ValueError
                v = int(v)
            elif t == "float":
                v = float(v)
            elif t == "bool":
                if not isinstance(v, bool):
                    raise ValueError
            elif t == "range":
                lo, hi = (float(x) for x in v)
                if not lo < hi:
                    raise RequestError(f"{label}: min must be below max")
                v = [lo, hi]
            elif t in ("file", "sample"):
                v = str(Path(v).expanduser())
                if not os.path.isfile(v):
                    raise RequestError(f"{label}: file not found: {v}")
            elif t == "dir":
                v = str(Path(v).expanduser())
                if not os.path.isdir(v):
                    raise RequestError(f"{label}: folder not found: {v}")
            elif t in ("choice",):
                ch = _choices(p, workflow)
                match = [c for c in ch if str(c) == str(v)]
                if not match:
                    raise RequestError(f"{label}: must be one of {', '.join(map(str, ch))}")
                v = match[0]
            else:
                v = str(v)
        except (TypeError, ValueError) as e:
            if isinstance(e, RequestError):
                raise
            raise RequestError(f"{label}: invalid value {v!r}")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if "min" in p and v < p["min"]:
                raise RequestError(f"{label}: must be at least {p['min']}")
            if "max" in p and v > p["max"]:
                raise RequestError(f"{label}: must be at most {p['max']}")
        out[key] = v
    return {k: v for k, v in out.items() if _visible(idx[k], out, subcommand)}


def _feature_table(path: str) -> str:
    if os.path.isdir(path):
        ft = os.path.join(path, "Feature_table.tsv")
        if not os.path.exists(ft):
            raise RequestError(f"No Feature_table.tsv in {path}")
        return ft
    return path


def resolve_input(subcommand, workflow, values, path) -> str:
    """The path asari expects for -i, from a folder or file the user chose."""
    path = str(Path(path).expanduser())
    if not os.path.exists(path):
        raise RequestError(f"Not found: {path}")
    if subcommand == "deconvolute":
        return _feature_table(path)
    if subcommand == "annotate":
        algo = values.get("search_algorithm")
        if workflow == "LC" or (workflow == "LCMSMS" and algo in ("mz", "rtmz")):
            return _feature_table(path)
        if workflow == "GC" and os.path.isdir(path):
            pseudo = sorted(glob.glob(os.path.join(path, "*_denovo_pseudospectra.json")))
            return pseudo[0] if pseudo else _feature_table(path)
        if workflow in ("LCMSMS", "MSMS") and not values.get("db"):
            # asari bundles no MS/MS library; without --db it prints a note and exits 0.
            raise RequestError("MS/MS annotation needs an MS/MS library: set 'Database / library file' "
                               "(.npz index, .msp, .mgf or .json)")
        if workflow in ("LCMSMS", "MSMS") and os.path.isdir(path):
            if not any(os.path.exists(os.path.join(path, f))
                       for f in ("ms2_spectra.json", "ms2_spectra.msp")):
                raise RequestError(f"No ms2_spectra.json or .msp in {path}: "
                                   "choose a folder with MS/MS spectra, or the spectra file")
    return path


def build(job_dir: Path, req: dict) -> dict:
    """req: subcommand, workflow, inputs, files, output_dir, name, values.
    Returns dict(args, command, yaml, values, n_inputs); writes files into job_dir."""
    sub = req["subcommand"]
    if sub not in SUBCOMMANDS:
        raise RequestError(f"Unknown subcommand {sub}")
    wf = req.get("workflow") if SUBCOMMANDS[sub]["workflows"] else None
    if SUBCOMMANDS[sub]["workflows"] and wf not in SUBCOMMANDS[sub]["workflows"]:
        raise RequestError(f"{sub} supports workflows {', '.join(SUBCOMMANDS[sub]['workflows'])}")
    values = clean_values(sub, wf, req.get("values") or {})
    inputs = [i for i in (req.get("inputs") or []) if i and str(i).strip()]
    if not inputs:
        raise RequestError("Choose an input")

    args = [sub]
    if wf:
        args += ["--workflow", wf]
    n_inputs = 0
    job_dir.mkdir(parents=True, exist_ok=True)

    if sub == "process":
        folder = str(Path(inputs[0]).expanduser())
        all_files = list_mzml(folder)
        if not all_files:
            raise RequestError(f"No .mzML files in {folder}")
        args += ["-i", folder]
        chosen = req.get("files")
        if chosen:
            unknown = set(chosen) - set(all_files)
            if unknown:
                raise RequestError(f"Not in the folder: {', '.join(sorted(unknown)[:5])}")
            if len(chosen) < len(all_files):
                lst = job_dir / "files.txt"
                lst.write_text("\n".join(os.path.join(folder, f) for f in chosen) + "\n")
                args += ["--files", str(lst)]
        n_inputs = len(chosen or all_files)
    elif sub == "peek":
        f = str(Path(inputs[0]).expanduser())
        if not (os.path.isfile(f) and f.lower().endswith(".mzml")):
            raise RequestError("Peek needs one .mzML file")
        args += ["-i", f]
        n_inputs = 1
    elif sub == "join":
        if len(inputs) < 2:
            raise RequestError("Join needs at least two inputs")
        resolved = []
        for i in inputs:
            p = str(Path(i).expanduser())
            if not os.path.exists(p):
                raise RequestError(f"Not found: {p}")
            resolved.append(p)
        lst = job_dir / "inputs.txt"
        lst.write_text("\n".join(resolved) + "\n")
        args += ["-i", str(lst)]
        n_inputs = len(resolved)
    else:
        args += ["-i", resolve_input(sub, wf, values, inputs[0])]
        n_inputs = 1

    output_dir = str(Path(req["output_dir"]).expanduser())
    args += ["-o", output_dir, "-j", req["name"]]

    notes = []
    yaml_values = {}
    for key, v in values.items():
        if key == "adduct_table":
            # Not an asari option: the worker applies it (adducts.py). Copied, so the run
            # keeps the table it used even if the user's file changes later.
            try:
                adducts.write(adducts.parse(v), job_dir / "adducts.tsv")
            except adducts.AdductTableError as e:
                raise RequestError(str(e))
            notes.append(f"Adduct table {v} is applied by Asari Desktop "
                         "(the asari command line has no option for it).")
        elif key in CLI_FLAGS and _asari_version() >= CLI_FIXED_IN.get(key, (0,)):
            args += [CLI_FLAGS[key], _num(v)]
        elif key == "multicores":
            args += ["-c", str(v)]
        else:
            yaml_values[key] = v

    yaml_text = None
    if yaml_values:
        yaml_text = ("# asari parameters set in Asari Desktop; all others are asari defaults.\n"
                     + yaml.safe_dump(yaml_values, sort_keys=False))
        pfile = job_dir / "parameters.yaml"
        pfile.write_text(yaml_text)
        args += ["-p", str(pfile)]

    return {"args": args, "command": shlex.join(["asari", *args]), "yaml": yaml_text,
            "values": values, "n_inputs": n_inputs, "workflow": wf, "notes": notes}
