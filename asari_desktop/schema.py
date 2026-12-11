"""Parameter schema for the UI, built from the installed asari.

Live from asari (so a new asari version shows up without code changes):
- defaults: asari.default_parameters.PARAMETERS
- help text: argparse help of `asari` options, else the comment next to each
  default in default_parameters.py
- workflows and their descriptions: asari.main.WORKFLOWS
Curated here: grouping, labels, which subcommand/workflow a parameter applies
to, and conditions (show_if). Parameters asari has but this file does not list
appear under "Other parameters".

How values reach asari is decided in command.py (YAML parameter file, or CLI
flag where asari recomputes a value from others).
"""

import argparse
import functools
import inspect
import os
import re

WORKFLOW_LABELS = {"LC": "LC-MS", "GC": "GC-MS", "LCMSMS": "LC-MS/MS (DDA)",
                   "MSMS": "MS/MS only", "DIMS": "Direct infusion"}

SUBCOMMANDS = {
    "process": {
        "label": "Process",
        "summary": "mzML files to a feature table (peak detection, m/z and RT alignment).",
        "workflows": ["LC", "GC", "LCMSMS", "MSMS", "DIMS"],
        "input": "mzml_dir",
    },
    "deconvolute": {
        "label": "Deconvolute",
        "summary": "Group features into empirical compounds (LC: khipu isotopes/adducts) "
                   "or pseudospectra (GC).",
        "workflows": ["LC", "LCMSMS", "GC"],
        "input": "result",
        "input_hint": "a feature table (Feature_table.tsv, or a folder with one)",
    },
    "annotate": {
        "label": "Annotate",
        "summary": "Match features or spectra to a compound database or spectral library.",
        "workflows": ["LC", "LCMSMS", "MSMS", "GC"],
        "input": "result",
        "input_hint": "a feature table, MS/MS spectra or GC pseudospectra "
                      "(the file, or a folder with one)",
    },
    "join": {
        "label": "Join",
        "summary": "Merge feature tables of several runs, or combine annotation results.",
        "workflows": ["LC", "GC", "LCMSMS"],
        "input": "result_list",
        "input_hint": "two or more feature tables or annotation results (files or folders)",
    },
    "peek": {
        "label": "Peek",
        "summary": "Statistics of a single mzML file: scans, mass accuracy, suggested peak height. "
                   "Standalone: independent of the other subcommands.",
        "workflows": [],
        "input": "mzml_file",
        "standalone": True,
    },
}

GROUPS = [
    ("essentials", "Essentials"),
    ("peak", "Peak detection"),
    ("mass", "Mass tracks"),
    ("rt", "Retention time alignment"),
    ("samples", "Samples and grouping"),
    ("ms2", "MS/MS spectra"),
    ("gc", "GC-MS and retention index"),
    ("deconv", "Deconvolution"),
    ("adducts", "Adducts"),
    ("anno", "Annotation and database"),
    ("join", "Join"),
    ("output", "Output and performance"),
    ("other", "Other parameters"),
]

ALL = "*"
P3 = "LC GC LCMSMS"          # workflows with chromatographic peak detection


def _p(key, group, type_, label, applies, **kw):
    return {"key": key, "group": group, "type": type_, "label": label,
            "applies": {s: (wf.split() if wf != ALL else ALL) for s, wf in applies.items()}, **kw}


CATALOG = [
    # essentials
    _p("mode", "essentials", "choice", "Ionization mode",
       {"process": ALL, "deconvolute": "LC LCMSMS", "annotate": "LC LCMSMS MSMS"},
       choices=["pos", "neg"], choice_labels={"pos": "Positive", "neg": "Negative"}),
    _p("mz_tolerance_ppm", "essentials", "float", "Mass tolerance (ppm)",
       {"process": ALL, "deconvolute": "LC LCMSMS", "annotate": "LC LCMSMS",
        "join": ALL, "peek": ALL}, min=0.1, max=100),

    # peak detection
    _p("autoheight", "peak", "bool", "Estimate min peak height from the data",
       {"process": P3}),
    _p("min_peak_height", "peak", "int", "Min peak height", {"process": P3},
       show_if={"autoheight": False}, min=1),
    _p("min_prominence_threshold", "peak", "int", "Min peak prominence", {"process": P3},
       default_note="0.33 × min peak height", min=1),
    _p("min_intensity_threshold", "peak", "int", "Min intensity (baseline filter)",
       {"process": "LC GC LCMSMS DIMS", "peek": ALL}, min=1),
    _p("signal_noise_ratio", "peak", "float", "Signal-to-noise ratio", {"process": P3}, min=0),
    _p("min_timepoints", "peak", "int", "Min data points per peak", {"process": P3}, min=1),
    _p("min_peak_ratio", "peak", "float", "Min peak ratio to ROI max", {"process": P3}, min=0),
    _p("wlen", "peak", "int", "Prominence window (scans)", {"process": P3}, min=1),
    _p("gaussian_shape", "peak", "float", "Min goodness of Gaussian fit", {"process": P3},
       min=0, max=1),
    _p("peak_shape_method", "peak", "choice", "Peak shape method", {"process": P3},
       choices=["grid", "fit"]),
    _p("peak_area", "peak", "choice", "Peak area", {"process": P3},
       choices=["sum", "auc", "gauss"]),
    _p("min_min_peak_height", "peak", "int", "Autoheight: lower bound", {"process": P3},
       show_if={"autoheight": True}),
    _p("dynamic_range", "peak", "int", "Autoheight: dynamic range", {"process": P3},
       show_if={"autoheight": True}),
    _p("num_files_to_check", "peak", "int", "Autoheight: files to check", {"process": P3},
       show_if={"autoheight": True}),

    # mass tracks
    _p("mass_range", "mass", "range", "m/z range", {"process": ALL},
       help="m/z range of mass tracks extracted from the data (min, max)"),
    _p("correction_tolerance_ppm", "mass", "float", "Mass correction threshold (ppm)",
       {"process": ALL}),

    # RT alignment
    _p("rt_align_on", "rt", "bool", "Align retention time", {"process": P3}),
    _p("reference", "rt", "sample", "Reference sample", {"process": P3},
       default_note="chosen by asari", show_if={"rt_align_on": True}),
    _p("cal_min_peak_height", "rt", "int", "Min peak height for RT calibration",
       {"process": P3}, default_note="10 × min peak height", show_if={"rt_align_on": True}),
    _p("peak_number_rt_calibration", "rt", "int", "Min landmark peaks per sample",
       {"process": P3}, show_if={"rt_align_on": True}),
    _p("rtime_tolerance", "rt", "float", "RT tolerance", {"process": P3},
       show_if={"rt_align_on": True}),
    _p("max_retention_shift", "rt", "int", "Max retention shift (scans)", {"process": P3},
       optional=True, show_if={"rt_align_on": True}),
    _p("num_lowess_iterations", "rt", "int", "LOWESS iterations", {"process": P3},
       show_if={"rt_align_on": True}),
    _p("rt_standards", "rt", "file", "RT standards table", {"process": P3},
       file_types=["tsv", "csv"], show_if={"rt_align_on": True}),
    _p("rt_standards_window", "rt", "float", "RT standards search window (s)",
       {"process": P3}, show_if={"rt_align_on": True}),
    _p("drop_unaligned_samples", "rt", "bool", "Drop samples that fail RT alignment",
       {"process": P3}, show_if={"rt_align_on": True}),

    # samples
    _p("process_by_groups", "samples", "bool", "Process sample groups separately (by TIC)",
       {"process": P3}),
    _p("merge_split_features", "samples", "bool", "Merge split features", {"process": P3}),
    _p("merge_complementary_rows", "samples", "bool", "Merge complementary mass-grid rows",
       {"process": P3}),
    _p("project_sample_number_small", "samples", "int", "Small-study sample number",
       {"process": P3}),

    # MS/MS
    _p("cluster_ms2", "ms2", "bool", "Cluster MS/MS spectra", {"process": "LCMSMS MSMS"}),
    _p("ms2_cluster_method", "ms2", "choice", "Clustering method",
       {"process": "LCMSMS MSMS"}, choices=["greedy", "hcl"], show_if={"cluster_ms2": True}),
    _p("ms2_similarity_threshold", "ms2", "float", "Min similarity to join a cluster",
       {"process": "LCMSMS MSMS"}, min=0, max=1,
       show_if={"cluster_ms2": True, "ms2_cluster_method": "greedy"}),
    _p("ms2_cluster_score", "ms2", "choice", "Clustering similarity score",
       {"process": "LCMSMS MSMS"}, choices=["entropy", "cosine"],
       show_if={"cluster_ms2": True, "ms2_cluster_method": "greedy"}),
    _p("precursor_features", "ms2", "bool", "Feature table from MS/MS precursors",
       {"process": "LCMSMS"}),
    _p("precursor_rt_window", "ms2", "float", "Precursor RT window (s)", {"process": "LCMSMS"},
       show_if={"precursor_features": True}),

    # GC / RI
    _p("kovats", "gc", "file", "Kovats standards (RI)",
       {"process": "GC", "deconvolute": "GC", "annotate": "GC", "join": "GC"},
       file_types=["tsv", "txt", "csv"]),
    _p("hires", "gc", "bool", "High-resolution data", {"deconvolute": "GC", "annotate": "GC"}),
    _p("ri_tolerance", "gc", "float", "RI tolerance", {"annotate": "GC", "join": "GC"}),
    _p("max_ri_delta", "gc", "float", "Max RI delta between candidates", {"annotate": "GC"}),

    # deconvolution
    _p("khipu_workflow", "deconv", "choice", "khipu workflow", {"deconvolute": "LC LCMSMS"},
       choices=["regular", "tracing"],
       choice_labels={"regular": "Regular (natural isotopes)",
                      "tracing": "Tracing (isotope-labeled samples)"}),
    _p("check_isotope_ratio", "deconv", "bool", "Check isotope abundance ratios",
       {"deconvolute": "LC LCMSMS"}, show_if={"khipu_workflow": "regular"}),
    _p("khipu_rtime_tolerance", "deconv", "float", "RT tolerance for grouping (s)",
       {"deconvolute": "LC LCMSMS"}),
    _p("deconvolution_algorithm", "deconv", "choice", "Deconvolution algorithm",
       {"deconvolute": "GC", "annotate": "GC"}, choices=["hcl", "adap", "nmf"],
       show_if={"search_algorithm": "forward"}, show_if_sub={"deconvolute": {}}),
    _p("max_core_features", "deconv", "int", "Max features for de novo empCpds",
       {"deconvolute": "GC", "annotate": "GC"}),
    _p("corr_cutoff", "deconv", "float", "Min intensity correlation to base peak",
       {"deconvolute": "GC", "annotate": "GC"}, min=0, max=1),

    # adducts (not an asari option; applied by the app's worker, see adducts.py)
    _p("adduct_table", "adducts", "file", "Adduct table",
       {"deconvolute": "LC LCMSMS", "annotate": "LC LCMSMS"}, app_option=True,
       file_types=["tsv", "csv", "txt"], default_note="asari's adducts",
       show_if={"search_algorithm": ["mz", "rtmz"]}, show_if_sub={"deconvolute": {}},
       help="Your own adducts instead of asari's. Columns: mz_diff, name, type (primary: "
            "relative to M+H+ / M-H-, used by khipu and MS1 annotation; extended: between any "
            "two ions, khipu only), mode (pos, neg or both). Each list the table has rows for "
            "replaces asari's; start from the default table."),

    # annotation
    _p("search_algorithm", "anno", "choice", "Search", {"annotate": "LC LCMSMS GC"},
       choices_by_workflow={"LC": ["mz", "rtmz"], "LCMSMS": ["reverse", "mz", "rtmz"],
                            "GC": ["reverse", "forward"]},
       default_by_workflow={"LC": "mz", "LCMSMS": "reverse", "GC": "reverse"},
       choice_labels={"mz": "MS1 by m/z (compound database)",
                      "rtmz": "MS1 by m/z and RT (in-house library)",
                      "reverse": "Spectral library, reverse search",
                      "forward": "Spectral library, forward search (de novo pseudospectra)"},
       choice_labels_by_workflow={"LCMSMS": {"reverse": "MS/MS spectral library"}}),
    _p("db", "anno", "file", "Database / library file", {"annotate": "LC LCMSMS MSMS GC"},
       file_types=["json", "msp", "mgf", "npz", "pkl"],
       default_note_by_workflow={"LC": "bundled: core blood metabolites (mz) or "
                                        "authentic library, HILIC pos (rtmz)",
                                 "GC": "bundled: GC-MS core library",
                                 "LCMSMS": "required for MS/MS search",
                                 "MSMS": "required"}),
    _p("preannotation", "anno", "dir", "Pre-annotation (khipu empCpds folder)",
       {"annotate": "LC LCMSMS"}, show_if={"search_algorithm": ["mz", "rtmz"]},
       from_runs={"subcommand": "deconvolute"}),
    _p("lc_rt_tolerance", "anno", "float", "RT tolerance for rtmz (s)",
       {"annotate": "LC LCMSMS", "join": "LC LCMSMS"},
       show_if={"search_algorithm": "rtmz"}, show_if_sub={"join": {"join_algorithm": "rtmz"}}),
    _p("score_algorithm", "anno", "choice", "Spectral similarity score",
       {"annotate": "LCMSMS MSMS GC"}, choices=["cosine", "entropy"],
       show_if={"search_algorithm": ["reverse", "forward"]}),
    _p("score_cutoff_cosine", "anno", "float", "Min cosine score",
       {"annotate": "LCMSMS MSMS GC"}, min=0, max=1,
       show_if={"score_algorithm": "cosine", "search_algorithm": ["reverse", "forward"]}),
    _p("score_cutoff_entropy", "anno", "float", "Min entropy score",
       {"annotate": "LCMSMS MSMS GC"}, min=0, max=1,
       show_if={"score_algorithm": "entropy", "search_algorithm": ["reverse", "forward"]}),
    _p("lcmsms_ms1_tolerance_in_da", "anno", "float", "Precursor m/z tolerance (Da)",
       {"annotate": "LCMSMS MSMS"}, show_if={"search_algorithm": "reverse"}),
    _p("lcmsms_ms2_tolerance_in_da", "anno", "float", "Fragment m/z tolerance (Da)",
       {"annotate": "LCMSMS MSMS"}, show_if={"search_algorithm": "reverse"}),
    _p("ms2_tolerance_in_da", "anno", "float", "Fragment m/z tolerance (Da)", {"annotate": "GC"}),
    _p("ms2_tolerance_in_ppm", "anno", "float", "Fragment m/z tolerance (ppm)",
       {"annotate": "GC"}),

    # join
    _p("join_algorithm", "join", "choice", "Join method", {"join": ALL},
       choices=["composite_table_merge", "rtmz", "annotation_combine"],
       choice_labels={"composite_table_merge": "Merge feature tables (m/z and RT alignment)",
                      "rtmz": "Match features by m/z and RT (or RI for GC)",
                      "annotation_combine": "Combine annotation results"}),
    _p("join_on_rt_failure", "join", "choice", "If a table fails RT alignment", {"join": ALL},
       choices=["stop", "skip"], show_if={"join_algorithm": "composite_table_merge"},
       choice_labels={"stop": "Stop", "skip": "Skip that table"}),
    _p("combine_inchikey_block", "join", "choice", "Match compounds by InChIKey",
       {"join": ALL}, choices=[1, 3], show_if={"join_algorithm": "annotation_combine"},
       choice_labels={1: "First block (skeleton)", 3: "Full key"}),

    # output and performance
    _p("diagnosis", "output", "bool", "Keep diagnostic data (RT alignment plot, asari viz)",
       {"process": P3}, app_default=True),
    _p("database_mode", "output", "choice", "Intermediate data storage", {"process": ALL},
       choices=["ondisk", "memory", "auto"]),
    _p("multicores", "output", "int", "CPU cores", {"process": ALL, "deconvolute": ALL,
       "annotate": ALL, "join": ALL, "peek": ALL}, default_note="all", min=0),
]

# asari keys not offered: set by the app, need matplotlib (not bundled), or unused.
HIDDEN = {"project_name", "workflow", "outdir", "input", "files", "run", "asari_version",
          "timestamp", "ppm", "debug_rtime_align", "do_mirror_plot", "vizualization_max_samples",
          "compress", "sample_metadata", "output_feature_table", "mass_grid_mapping",
          "annotation_filename", "json_empricalCompounds", "multicores",
          "reuse_intermediates"}   # dead code in asari 2: process.py only asserts it is None

# CLI dest names that differ from parameter keys
CLI_ALIASES = {"max_core_features": "denovo_limit", "do_mirror_plot": "mirror_plot",
               "mz_tolerance_ppm": "ppm"}


def _cli_options():
    """argparse options of `asari`, captured without running it."""
    from asari import main as asari_main

    class _Captured(Exception):
        pass

    captured = {}
    original = argparse.ArgumentParser.parse_args

    def grab(self, *a, **k):
        captured["parser"] = self
        raise _Captured

    argparse.ArgumentParser.parse_args = grab
    try:
        asari_main.build_parser()
    except _Captured:
        pass
    finally:
        argparse.ArgumentParser.parse_args = original

    out = {}
    for act in captured["parser"]._actions:
        longs = [s for s in act.option_strings if s.startswith("--")]
        if longs:
            out[act.dest] = {"flag": longs[0], "help": act.help, "choices": act.choices}
    return out


def _default_comments():
    """Help for parameters without a CLI flag, from the comments in asari's defaults file.
    A frozen app has no module source, so the spec ships default_parameters.py as data."""
    from asari import default_parameters
    try:
        src = inspect.getsource(default_parameters)
    except (OSError, TypeError):
        path = os.path.join(os.path.dirname(default_parameters.__file__), "default_parameters.py")
        try:
            with open(path, encoding="utf-8") as f:
                src = f.read()
        except OSError:
            return {}
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r"^\s*'(\w+)':\s*.+?,\s*#\s*(.+)$", src, re.M)}


def _jsonable(v):
    return list(v) if isinstance(v, tuple) else v


@functools.lru_cache(maxsize=1)
def get_schema() -> dict:
    import asari
    from asari.default_parameters import PARAMETERS
    from asari.main import WORKFLOWS

    cli = _cli_options()
    comments = _default_comments()
    params = []
    listed = set()
    for spec in CATALOG:
        key = spec["key"]
        listed.add(key)
        opt = cli.get(CLI_ALIASES.get(key, key))
        p = dict(spec)
        p["default"] = _jsonable(PARAMETERS.get(key))
        p["help"] = spec.get("help") or (opt or {}).get("help") or comments.get(key, "")
        p["cli_flag"] = (opt or {}).get("flag")
        params.append(p)

    # everything else asari has, so no parameter is out of reach
    for key, value in PARAMETERS.items():
        if key in listed or key in HIDDEN:
            continue
        if isinstance(value, bool):
            t = "bool"
        elif isinstance(value, int):
            t = "int"
        elif isinstance(value, float):
            t = "float"
        elif isinstance(value, (str, type(None))):
            t = "text"
        else:
            continue
        params.append({"key": key, "group": "other", "type": t, "label": key,
                       "applies": {"process": ALL, "deconvolute": ALL, "annotate": ALL,
                                   "join": ALL},
                       "default": value, "help": comments.get(key, ""),
                       "cli_flag": (cli.get(key) or {}).get("flag"), "optional": value is None})

    return {
        "asari_version": asari.__version__,
        "subcommands": SUBCOMMANDS,
        "workflows": {k: {"label": WORKFLOW_LABELS.get(k, k), "description": v}
                      for k, v in WORKFLOWS.items()},
        "groups": [{"key": k, "label": v} for k, v in GROUPS],
        "params": params,
    }


def param_index() -> dict:
    return {p["key"]: p for p in get_schema()["params"]}


def applies(p: dict, subcommand: str, workflow: str | None) -> bool:
    wfs = p["applies"].get(subcommand)
    if wfs is None:
        return False
    return wfs == ALL or workflow in wfs
