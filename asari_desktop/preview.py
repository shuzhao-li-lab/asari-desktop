"""Builds the result dashboard data.

The same plots as the asari.app results page, from the asari 2.x output layout
(Feature_table.tsv or asari_join_result.tsv at the project root, and
cmap.pickle only with --diagnosis True).
"""

import json
import os
import pickle

import numpy as np
import pandas as pd

META_COLUMNS = [
    "id_number", "id", "mz", "rtime", "rtime_left_base", "rtime_right_base",
    "parent_masstrack_id", "peak_area", "cSelectivity", "goodness_fitting",
    "snr", "detection_counts", "RI", "height", "parent_masstrack_id_operational",
]
MAX_POINTS = 50_000          # features sent to the browser for scatter plots
MAX_RT_POINTS = 400          # points per sample in the RT alignment plot


def _r(values, digits):
    return [None if not np.isfinite(v) else round(float(v), digits) for v in values]


def build_preview(project_dir: str) -> dict:
    # process: Feature_table.tsv; join (feature tables merged): asari_join_result.tsv
    table = os.path.join(project_dir, "Feature_table.tsv")
    if not os.path.exists(table):
        table = os.path.join(project_dir, "asari_join_result.tsv")
    header = pd.read_csv(table, sep="\t", nrows=0).columns.tolist()
    meta = [c for c in header if c in META_COLUMNS]
    samples = [c for c in header if c not in META_COLUMNS]
    if not meta:
        meta = header[:1]
    df = pd.read_csv(table, sep="\t", usecols=meta)

    n_features = len(df)
    sampled = df
    if n_features > MAX_POINTS:
        idx = np.sort(np.random.default_rng(0).choice(n_features, MAX_POINTS, replace=False))
        sampled = df.iloc[idx]

    description = (
        f"Project retrieved <strong>{n_features:,}</strong> features from "
        f"<strong>{len(samples)}</strong> samples. This dashboard shows all features of "
        "varying measurement quality; filter by snr, peak shape and cSelectivity for analysis."
    )
    if len(sampled) < n_features:
        description += f"<br>Plots show a random subset of {MAX_POINTS:,} features."

    preview = {
        "description": description,
        "n_features": n_features,
        "samples": samples,
        "id": sampled[meta[0]].astype(str).tolist(),
        "rt_align": None,
    }
    # Columns differ by workflow (e.g. DIMS has no RT peaks, GC may add RI): use what is there.
    derived = {
        "mz": ("mz", lambda c: _r(c, 4)),
        "rtime": ("rtime", lambda c: _r(c, 2)),
        "ri": ("RI", lambda c: _r(c, 1)),
        "peak_area_sqrt": ("peak_area", lambda c: _r(np.sqrt(c.clip(lower=0)), 1)),
        "log10_snr": ("snr", lambda c: _r(np.log10(c.clip(lower=0) + 1), 3)),
        "peak_shape": ("goodness_fitting", lambda c: _r(c, 3)),
        "c_selectivity": ("cSelectivity", lambda c: _r(c, 3)),
        "detection_counts": ("detection_counts", lambda c: c.fillna(0).astype(int).tolist()),
    }
    for out_key, (col, fn) in derived.items():
        if col in sampled.columns:
            try:
                preview[out_key] = fn(pd.to_numeric(sampled[col], errors="coerce"))
            except Exception:
                pass

    cmap_path = os.path.join(project_dir, "cmap.pickle")
    if os.path.exists(cmap_path):
        with open(cmap_path, "rb") as f:
            preview["rt_align"] = rt_alignment(pickle.load(f))
    return preview


def rt_alignment(cmap: dict) -> list:
    """Per sample: retention-time shift applied by asari, along the RT axis."""
    scan_rt = cmap["dict_scan_rtime"]
    rt_length = cmap["rt_length"]
    step = max(1, rt_length // MAX_RT_POINTS)
    scans = range(0, rt_length, step)
    out = []
    for rec in cmap["rt_records"]:
        d = rec.get("reverse_rt_cal_dict") or {}
        out.append({
            "name": rec["name"],
            "rtime": [round(scan_rt[k], 2) for k in scans],
            "shift": [round(scan_rt[d.get(k, k)] - scan_rt[k], 3) for k in scans],
        })
    return out


def write_preview(project_dir: str, out_path: str) -> dict:
    preview = build_preview(project_dir)
    with open(out_path, "w") as f:
        json.dump(preview, f)
    return preview
